"""為 CloudThree 載入固定版本的工具。只快取驗證過的壓縮檔，不變更系統套件。"""
from __future__ import annotations

import hashlib
import importlib
import importlib.util
import io
import json
import ntpath
import os
from pathlib import Path
import shutil
import stat
import sys
import sysconfig
import tempfile
import threading
from typing import Callable, NamedTuple
from urllib.parse import urlsplit
import urllib.request as http
import zipfile


class Missing(Exception):
    """使用者尚未同意下載，或快取版本不符。"""


class SetupError(Exception):
    """套件準備失敗。"""


_MIB = 1024 * 1024
_EXE = "codex-x86_64-pc-windows-msvc.exe"
_CLI_URL = "https://github.com/openai/codex/releases/download/rust-v0.180.0/" + _EXE + ".zip"
_CDN = {"github.com", "release-assets.githubusercontent.com",
        "objects.githubusercontent.com", "github-releases.githubusercontent.com"}


class _Package(NamedTuple):
    name: str
    version: str
    filename: str
    sha256: str
    limit: int


_PACKAGES = (
    _Package("typing_extensions", "4.15.0", "typing_extensions-4.15.0-py3-none-any.whl",
             "f0fa19c6845758ab08074a0cfa8b7aecb71c999ca73d62883bc25cc018c4e548", 2 * _MIB),
    _Package("grpcio", "1.76.0", "grpcio-1.76.0-cp313-cp313-win_amd64.whl",
             "f9f7bd5faab55f47231ad8dba7787866b69f5e93bc306e3915606779bbfb4ba8", 40 * _MIB),
    _Package("codex", "0.180.0", _EXE + ".zip",
             "d2255d6a79415c27b146af88255f6ea66844340f9d225bc1dda47be851fcf271", 256 * _MIB),
)
_lock = threading.Lock()
_runtime: tempfile.TemporaryDirectory | None = None


def _platform_check():
    if (os.name != "nt" or sys.implementation.name != "cpython" or
            sys.version_info[:2] != (3, 13) or sysconfig.get_platform() != "win-amd64"
            or sysconfig.get_config_var("Py_GIL_DISABLED")):
        raise SetupError("請使用 Windows 版 Python 3.13（x64 標準版）。")


def _cache_dir() -> Path:
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    if not local.is_absolute() or local.drive.startswith("\\\\"):
        raise SetupError("找不到本機使用者的應用程式資料夾。")
    folder = local / "CloudThree" / "Packages"
    for item in (folder.parent, folder):
        if item.is_symlink() or item.is_junction() or (item.exists() and not item.is_dir()):
            raise SetupError("快取位置含有連結或非資料夾項目，已停止。")
    return folder


def _validate_url(url, hosts):
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.hostname not in hosts or parts.port not in (None, 443)
            or parts.username is not None or parts.password is not None or parts.fragment
            or "\\" in url or any(ord(c) < 33 for c in url)):
        raise SetupError("下載來源不在允許的 HTTPS 網站清單內。")


class _Redirects(http.HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_url(newurl, self.hosts)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch(url, hosts, limit):
    _validate_url(url, hosts)
    req = http.Request(url, headers={"User-Agent": "CloudThree/1.0", "Accept-Encoding": "identity"})
    try:
        with http.build_opener(_Redirects(hosts)).open(req, timeout=45) as response:
            _validate_url(response.geturl(), hosts)
            if response.status != 200:
                raise SetupError("套件網站未傳回完整的檔案。")
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise SetupError("下載檔案超過預期大小，已停止。")
            return raw
    except SetupError:
        raise
    except Exception:
        raise SetupError("無法透過 HTTPS 下載套件，請確認網路、憑證及防火牆。") from None


def _download(pkg):
    if pkg.name == "codex":
        return _fetch(_CLI_URL, _CDN, pkg.limit)
    metadata = _fetch(f"https://pypi.org/pypi/{pkg.name}/{pkg.version}/json",
                      {"pypi.org"}, 8 * _MIB)
    try:
        options = [f for f in json.loads(metadata)["urls"] if f["filename"] == pkg.filename]
        if len(options) == 1:
            entry = options[0]
            url = entry["url"]
            if (entry.get("packagetype") == "bdist_wheel" and not entry.get("yanked")
                    and entry["digests"]["sha256"] == pkg.sha256
                    and urlsplit(url).path.endswith("/" + pkg.filename)):
                return _fetch(url, {"files.pythonhosted.org"}, pkg.limit)
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    raise SetupError(f"{pkg.name} 的 PyPI 檔名、版本或校驗資料不符，已停止。")


def _archive(pkg, cache, log, allow_download):
    path = cache / pkg.filename
    if path.is_symlink() or path.is_junction() or (path.exists() and not path.is_file()):
        raise SetupError("套件快取項目不是一般檔案，已停止。")
    if path.is_file() and path.stat().st_size <= pkg.limit:
        with path.open("rb") as f:
            raw = f.read(pkg.limit + 1)
        if len(raw) <= pkg.limit and hashlib.sha256(raw).hexdigest() == pkg.sha256:
            log(f"已驗證 {pkg.name} {pkg.version} 的快取。")
            return raw
        del raw
    if allow_download is not True:
        raise Missing(f"缺少已驗證的 {pkg.name} {pkg.version}。需先同意下載固定版本的套件。")
    log(f"正在下載 {pkg.name} {pkg.version}…")
    raw = _download(pkg)
    if len(raw) > pkg.limit or hashlib.sha256(raw).hexdigest() != pkg.sha256:
        raise SetupError(f"{pkg.name} 的 SHA-256 不符，已拒絕安裝。")
    cache.mkdir(parents=True, exist_ok=True)
    f = tempfile.NamedTemporaryFile(dir=cache, suffix=".part", delete=False)
    temp_path = Path(f.name)
    try:
        with f:
            f.write(raw)
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)
    log(f"已驗證 {pkg.name} {pkg.version} 的 SHA-256。")
    return raw


def _unpack(raw, folder, cli):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        seen = set()
        total = 0
        for member in z.infolist():
            name = member.orig_filename
            parts = name.removesuffix("/").split("/")
            key = tuple(p.casefold() for p in parts)
            kind = stat.S_IFMT(member.external_attr >> 16)
            if (name != member.filename or "\\" in name or ":" in name or
                    any(p in ("", ".", "..") or ntpath.isreserved(p) for p in parts)
                    or key in seen or kind not in (0, stat.S_IFREG, stat.S_IFDIR)):
                raise SetupError("壓縮檔包含不安全的路徑、連結或重複項目。")
            seen.add(key)
            if member.is_dir() or (cli and name != _EXE):
                continue
            total += member.file_size
            if total > (640 if cli else 160) * _MIB or len(seen) > 10000:
                raise SetupError("解壓縮後的檔案超過預期大小。")
            target = folder.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(member) as source, target.open("xb") as dest:
                shutil.copyfileobj(source, dest, length=_MIB)
        if cli and not (folder / _EXE).is_file():
            raise SetupError("Codex 壓縮檔根目錄找不到指定的執行檔。")


def _activate(packages):
    if any(k in ("grpc", "typing_extensions") or k.startswith("grpc.") for k in sys.modules):
        raise SetupError("此程序已載入其他來源的套件，請從工具的啟動檔重新執行。")
    sys.path.insert(0, str(packages))
    try:
        importlib.invalidate_caches()
        for name in ("typing_extensions", "grpc"):
            spec = importlib.util.find_spec(name)
            if not spec or not spec.origin or not Path(spec.origin).resolve().is_relative_to(packages):
                raise SetupError("找不到已驗證的私有套件。")
            importlib.import_module(name)
    except Exception:
        sys.path.remove(str(packages))
        raise SetupError("無法載入已驗證的 gRPC 套件，請檢查 Python 版本及環境後重啟工具。") from None


def ensure(log: Callable[[str], None], allow_download: bool = False) -> Path:
    """傳回本次執行專用的 Codex 路徑。只有明確傳入 True 才會下載檔案。"""
    global _runtime
    with _lock:
        if _runtime is not None:
            return Path(_runtime.name) / _EXE
        try:
            _platform_check()
            cache = _cache_dir()
            temp = tempfile.TemporaryDirectory(prefix="CloudThree-", ignore_cleanup_errors=True)
            root = Path(temp.name).resolve()
            try:
                for pkg in _PACKAGES:
                    archive = _archive(pkg, cache, log, allow_download)
                    _unpack(archive, root if pkg.name == "codex" else root / "lib", pkg.name == "codex")
                    del archive
                _activate(root / "lib")
            except BaseException:
                temp.cleanup()
                raise
            _runtime = temp
            return root / _EXE
        except (Missing, SetupError):
            raise
        except Exception:
            raise SetupError("無法讀取或解壓縮套件，請檢查暫存資料夾權限及磁碟空間。") from None
