"""New, isolated ChatGPT sign-in through an official Codex app-server.
No local login store, environment credential, browser session or cookie is read.
Only the session deliberately created here can authorize the fixed cloud service.
"""
from __future__ import annotations

import base64
import json
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path


class Stop(Exception):
    """Only sanitized, user-facing messages should be passed to this class."""


@dataclass(frozen=True)
class Login:
    account: str
    label: str
    expires: int
    bearer: str = field(repr=False)

    def check(self):
        if self.expires <= time.time() + 90:
            raise Stop("本次授權即將到期，請關閉工具並重新登入。")


def scoped_login(profile, auth):
    # The service validates its own credential. Payload fields are used only to
    # select routing and reject stale sessions, never to grant permission.
    msg = "無法從這次登入確認 ChatGPT 工作區。請勿貼上密碼、Cookie 或權杖。"
    try:
        acct = profile["account"]
        token = auth["authToken"]
        if (acct.get("type") != "chatgpt" or auth.get("authMethod") != "chatgpt"
                or not isinstance(token, str) or len(token) > 32768
                or not re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", token)):
            raise ValueError
        mid = token.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(mid + "=" * (-len(mid) % 4)))
        account = data["https://api.openai.com/auth"]["chatgpt_account_id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,100}", account):
            raise ValueError
        exp = data["exp"]
        if type(exp) is not int:
            raise ValueError
        name = acct.get("workspaceName") or "ChatGPT"
        name = "".join(ch for ch in name if ch.isprintable())[:32]
        addr = str(acct.get("email") or "")
        mail = (addr[0] + "…@" + addr.rsplit("@", 1)[1][:50]) if "@" in addr else ""
        session = Login(account, f"{name}   {mail}   工作區末碼 {account[-6:]}", exp, token)
    except Exception:
        raise Stop(msg) from None
    session.check()
    return session


def validate_url(url):
    try:
        parts = urllib.parse.urlsplit(url)
        q = urllib.parse.parse_qs(parts.query)
        redirect = urllib.parse.urlsplit(q["redirect_uri"][0])
        if (parts.scheme == "https" and parts.netloc == "auth.openai.com"
                and parts.path in ("/oauth/authorize", "/authorize")
                and q.get("state") and q.get("code_challenge")
                and q.get("code_challenge_method") == ["S256"]
                and len(q["redirect_uri"]) == 1 and redirect.scheme == "http"
                and redirect.hostname in ("localhost", "127.0.0.1", "::1")
                and not redirect.username and not redirect.password
                and redirect.port and redirect.path == "/auth/callback"):
            return url
    except Exception:
        pass
    raise Stop("登入網址不符合 OpenAI 官方授權流程，未開啟瀏覽器。")


class Stdio:
    def __init__(self, proc, cancel):
        self.proc, self.cancel = proc, cancel
        self.seq = 0
        self.events = queue.Queue(maxsize=512)
        self.completions = {}
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        try:
            while True:
                line = self.proc.stdout.readline(8 * 1024 * 1024 + 1)
                if not line or len(line) > 8 * 1024 * 1024:
                    break
                self.events.put(json.loads(line), timeout=1)
        except Exception:
            pass
        try:
            self.events.put_nowait(None)
        except queue.Full:
            pass

    def _send(self, body):
        try:
            self.proc.stdin.write(json.dumps(body, separators=(",", ":")).encode() + b"\n")
            self.proc.stdin.flush()
        except Exception:
            raise Stop("無法連線至本次的 Codex 登入程序。") from None

    def receive(self, deadline):
        while not self.cancel.is_set():
            if time.monotonic() >= deadline:
                raise Stop("等待登入逾時。請關閉這次授權頁，再重新登入。")
            try:
                msg = self.events.get(timeout=0.3)
            except queue.Empty:
                continue
            if not isinstance(msg, dict):
                raise Stop("Codex 登入程序已結束或格式不符。請確認 Windows 能執行 Codex。")
            if "method" in msg and "id" in msg:
                raise Stop("登入期間收到非預期的額外要求，已停止。")
            if msg.get("method") == "account/login/completed":
                result = msg.get("params", {})
                self.completions[result.get("loginId")] = result.get("success") is True
            return msg
        raise Stop("已取消本次登入。")

    def request(self, method, params, timeout=45):
        self.seq += 1
        self._send({"id": self.seq, "method": method, "params": params})
        end = time.monotonic() + timeout
        while True:
            obj = self.receive(end)
            if obj.get("id") != self.seq:
                continue
            if "error" in obj or not isinstance(obj.get("result"), dict):
                raise Stop("登入程序未能完成 " + method + "，沒有改用其他登入方式。")
            return obj["result"]

    def sign_in(self, home, log, opener):
        result = self.request("initialize", {
            "clientInfo":{"name":"cloud_three","title":"Cloud Three","version":"1.0.0"},
            "capabilities":{"experimentalApi": False}})
        actual = result.get("codexHome")
        if not actual or not Path(actual).samefile(home):
            raise Stop("無法確認登入環境已隔離，已取消。")
        self._send({"method":"initialized","params":{}})
        cfg = self.request("config/read", {"includeLayers":False}).get("config", {})
        if cfg.get("cli_auth_credentials_store") != "ephemeral":
            raise Stop("無法確認只在記憶體中登入，已取消。")
        previous = self.request("account/read", {"refreshToken":False})
        if previous.get("account", "missing") is not None:
            raise Stop("發現既有登入，為避免混用帳戶，已取消。")
        flow = self.request("account/login/start", {"type":"chatgpt"})
        key = flow.get("loginId")
        if not key or flow.get("type") != "chatgpt":
            raise Stop("Codex 未回傳新的 ChatGPT 登入流程。")
        url = validate_url(flow.get("authUrl"))
        log("請在瀏覽器的 OpenAI 登入頁選擇原帳戶與工作區。限時 5 分鐘。")
        if not opener(url, new=2):
            raise Stop("無法啟動預設瀏覽器。")
        deadline = time.monotonic() + 300
        while key not in self.completions:
            self.receive(deadline)
        if not self.completions[key]:
            raise Stop("本次登入未獲授權。")
        profile = self.request("account/read", {"refreshToken":False})
        auth = self.request("getAuthStatus", {"includeToken":True, "refreshToken":False})
        return scoped_login(profile, auth)


@contextmanager
def fresh_cli(exe):
    keep = {"SYSTEMROOT","WINDIR","SYSTEMDRIVE","COMSPEC","PATH","TEMP","TMP",
            "LOCALAPPDATA","APPDATA","USERPROFILE","HOMEDRIVE","HOMEPATH",
            "PROGRAMDATA","PROGRAMFILES","PROGRAMFILES(X86)","COMMONPROGRAMFILES",
            "NUMBER_OF_PROCESSORS","PROCESSOR_ARCHITECTURE","PATHEXT","USERNAME"}
    env = {k:v for k,v in os.environ.items() if k.upper() in keep}
    with tempfile.TemporaryDirectory(prefix="cloudthree_login_", ignore_cleanup_errors=True) as td:
        home = Path(td).resolve()
        env.update(CODEX_HOME=str(home), RUST_LOG="off")
        # No local profile, user CLI cache, project extensions or custom auth headers.
        cmd = [str(exe), "-c", 'cli_auth_credentials_store="ephemeral"',
               "-c", "analytics.enabled=false", "-c", "check_for_update_on_startup=false",
               "app-server", "--listen", "stdio://"]
        try:
            p = subprocess.Popen(cmd, cwd=home, env=env, shell=False,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError:
            raise Stop("Codex 無法啟動，請檢查 Windows x64 和 Microsoft Visual C++ 執行階段。") from None
        try:
            yield p, home
        finally:
            try:
                p.stdin.close()
                p.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                if p.poll() is None:
                    p.terminate()
                    p.wait(timeout=5)
            p.stdout.close()


def login(exe, log, cancel):
    with fresh_cli(exe) as (p, home):
        return Stdio(p, cancel).sign_in(home, log, webbrowser.open)
