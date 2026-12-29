"""Session-scoped target selection, approval and serial post-checked mutations."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from time import monotonic
from urllib.parse import urlsplit
from access import Stop
from cloud import MissingRow
from wire import Row, WireError
import re
import unicodedata

TPE = timezone(timedelta(hours=8))
# Synthetic records for the in-memory demonstration and offline tests only.
SAMPLE_ID = "00000000-0000-4000-8000-000000000100"
SAMPLE_ROWS = (
    ("orchid", "2001-01-01 10:00"),
    ("maple", "2001-01-02 11:00"),
    ("海岸散步筆記", "2001-01-03 12:00"),
)


@dataclass(frozen=True, slots=True)
class Selection:
    rows: tuple[tuple[str, str], ...]
    pins: tuple[str, ...]


DEMO = Selection(SAMPLE_ROWS, (SAMPLE_ID, "", ""))


def from_inputs(fields):
    """Validate local inputs before opening the login page. Never open pasted URLs."""
    from wire import id_request
    if len(fields) != 3:
        raise Stop("請提供三筆目標。")
    rows, pins = [], []
    for index, (title, stamp, link) in enumerate(fields, 1):
        stamp, link = stamp.strip(), link.strip()
        if (not title.strip() or len(title) > 160 or title != title.strip()
                or any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in title)):
            raise Stop(f"第 {index} 筆請輸入完整標題，勿含前後空白、控制字元或換行。")
        if normalize(title) in {normalize(t) for t, _ in rows}:
            raise Stop("三筆標題必須不同，請確認易混淆的大小寫與全半形。")
        try:
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}", stamp):
                raise ValueError()
            datetime.strptime(stamp, "%Y-%m-%d %H:%M")
        except ValueError:
            raise Stop(f"第 {index} 筆請填寫有效的台北時間，格式為 YYYY-MM-DD HH:MM。") from None
        key = ""
        if index == 1 or link:
            key = link.rsplit("/", 1)[-1]
            try:
                id_request(key)
            except WireError:
                raise Stop(f"第 {index} 筆請從原對話複製有效的私人網址。") from None
            if not link_matches(link, key):
                raise Stop(f"第 {index} 筆請使用不含參數的原對話網址，勿使用分享網址。")
            if key in pins:
                raise Stop("三筆目標不可使用同一個識別碼。")
        rows.append((title, stamp))
        pins.append(key)
    return Selection(tuple(rows), tuple(pins))


def _bound(selection, rows):
    return (len(rows) == len(selection.rows) == len(selection.pins) == 3
            and bool(selection.pins[0]) and len({row.id for row in rows}) == 3
            and all(row.title == spec[0] and (not pin or row.id == pin)
                    for row, spec, pin in zip(rows, selection.rows, selection.pins)))


PHRASE = "只刪除這三筆"
MAX_PAGES = 512
MAX_ROWS = 30000


def minute(t):
    return datetime.fromtimestamp(t, TPE).strftime("%Y-%m-%d %H:%M")


def friendly(e):
    if isinstance(e, Stop):
        return str(e)
    if isinstance(e, WireError):
        return "雲端資料格式不符，已停止。未使用推測值。"
    return "程序例外（" + type(e).__name__ + "），已停止。"


def inventory(remote, log, cancel):
    found = {}
    for archived in (True, False):
        cursor, used = "", set()
        for p in range(1, MAX_PAGES + 1):
            if cancel.is_set():
                raise Stop("已停止讀取。")
            log(("已封存" if archived else "未封存") + f"清單   •   第 {p} 頁")
            page, nxt = remote.page(archived, cursor)
            if not page and nxt:
                raise Stop("清單中途回傳空頁。")
            for row in page:
                if row.id in found or row.archived is not archived:
                    raise Stop("清單跨頁重複或狀態改變，請稍後重新掃描。")
                if not row.session.strip() or row.created <= 0 or row.updated < row.created:
                    raise Stop("部分資料欠缺對話關聯或時間，無法核對。")
                if len(found) >= MAX_ROWS:
                    raise Stop("清單超出核對上限。")
                found[row.id] = row
            if not nxt:
                break
            if nxt in used or len(nxt) > 8192:
                raise Stop("分頁游標重複或無效，清單可能不完整。")
            used.add(nxt)
            cursor = nxt
        else:
            raise Stop("分頁數量超出核對上限。")
    return found


def normalize(title):
    return unicodedata.normalize("NFKC", title).casefold().strip()


def requirements(row, all_rows):
    if row.source != "user":
        return "非使用者建立，或來源不明"
    if row.ephemeral or row.project or row.parent or row.spawn_parent or row.fork or row.subagent:
        return "屬於專案、分支、暫存或附屬對話"
    if row.scope not in (0, 1) or not row.session:
        return "無法確認關聯範圍"
    if row.status not in ("idle", "notLoaded"):
        return "正在使用、發生錯誤或狀態不明"
    for other in all_rows.values():
        if other.id == row.id:
            continue
        if (row.id in (other.parent, other.fork, other.spawn_parent, other.session)
                or row.session in (other.session, other.id)):
            return "另有可見的分支、附屬或同組對話"
    return ""


@dataclass(frozen=True, slots=True)
class Match:
    title: str
    row: Row | None = None
    issue: str = ""
    need_link: bool = False


def select_one(data, index, selection):
    title, first = selection.rows[index]
    matches = [r for r in data.values() if normalize(r.title) == normalize(title)]
    if len(matches) != 1:
        return Match(title, issue=("找不到完全相同的標題" if not matches else "有同名或近似名稱，無法唯一識別"))
    r = matches[0]
    if r.title != title:
        return Match(title, issue="標題大小寫、字形或空格不符")
    if selection.pins[index] and r.id != selection.pins[index]:
        return Match(title, issue="與本次輸入的私人網址識別碼不符")
    if minute(r.created) > first or minute(r.updated) < first:
        return Match(title, r, "建立或更新時間與輸入資料不符")
    problem = requirements(r, data)
    # A changed update time is not identity evidence. Require an independently
    # copied original URL for either unknown UUID when the minute has changed.
    return Match(title, r, problem, not selection.pins[index] and minute(r.updated) != first)


@dataclass(frozen=True, slots=True)
class Review:
    account: str
    matches: tuple[Match, ...]
    before: frozenset[str]
    until: float
    selection: Selection

    @property
    def ready(self):
        return len(self.matches) == 3 and all(m.row and not m.issue for m in self.matches)


def scan(remote, log, cancel, selection):
    log("正在讀取雲端清單。")
    account = remote.account
    data = inventory(remote, log, cancel)
    matched = []
    for i, (name, _) in enumerate(selection.rows):
        match = select_one(data, i, selection)
        if match.row and not match.issue:
            if cancel.is_set():
                raise Stop("已取消。")
            log(f"比對單筆資料   •   {i+1} / 3")
            if remote.read(match.row.id) != match.row:
                raise Stop(f"第 {i+1} 筆的清單與單筆資料不相符，已停止。")
        matched.append(match)
    if account != remote.account or cancel.is_set():
        raise Stop("帳戶已變更或已取消。")
    return Review(account, tuple(matched), frozenset(data), monotonic() + 600, selection)


def link_matches(value, expected):
    # Accept only an original non-public conversation link. No outgoing URL access.
    if (not isinstance(value, str) or len(value) > 1024 or not value.isascii()
            or "?" in value or "#" in value
            or not value.isprintable() or any(c.isspace() for c in value)):
        return False
    try:
        p = urlsplit(value)
        return (not p.fragment and not p.query and (
            (p.scheme == "https" and p.netloc == "chatgpt.com"
             and p.path in ("/local/" + expected, "/c/" + expected))
            or (p.scheme == "codex" and p.netloc == "threads" and p.path == "/" + expected)))
    except ValueError:
        return False


@dataclass(frozen=True, slots=True)
class Approval:
    account: str
    before: frozenset[str]
    rows: tuple[Row, ...]
    until: float
    selection: Selection


def approve(review, checked, links, phrase, no_side_chats):
    if not review.ready or monotonic() >= review.until:
        raise Stop("清單尚未通過核對或已超過 10 分鐘，請重新掃描。")
    if (len(checked) != 3 or not all(v is True for v in checked) or len(links) != 3
            or phrase != PHRASE or no_side_chats is not True):
        raise Stop("請逐筆確認、核對有無附屬對話，再完整輸入確認文字。")
    for i, m in enumerate(review.matches):
        if m.need_link and not link_matches(links[i], m.row.id):
            raise Stop(f"第 {i+1} 筆時間已改變，請核對原對話網址。請勿使用分享網址。")
    rows = tuple(m.row for m in review.matches)
    if not _bound(review.selection, rows) or any(r.id not in review.before for r in rows):
        raise Stop("目標清單與原始指定項目不符。")
    return Approval(review.account, review.before, rows, min(review.until, monotonic() + 300), review.selection)


@dataclass(frozen=True, slots=True)
class Report:
    completed: tuple[str, ...]
    uncertain: str
    note: str


def _preflight(remote, permission, remaining, allowed, data, cancel):
    if frozenset(data) != allowed or permission.account != remote.account:
        raise Stop("帳戶或可見對話清單已變動，停止後續操作。")
    for i, row in remaining:
        current = select_one(data, i, permission.selection)
        if current.issue or current.row != row or remote.read(row.id) != row:
            raise Stop(f"第 {i+1} 筆資料、狀態或關聯已改變。")
    if (cancel.is_set() or monotonic() >= permission.until or permission.account != remote.account):
        raise Stop("確認已失效或收到停止要求。")


def execute(remote, permission, log, cancel, progress):
    done = []
    pending = ""
    try:
        if (not isinstance(permission, Approval) or len(permission.rows) != 3
                or len(set(r.id for r in permission.rows)) != 3
                or permission.account != remote.account
                or not _bound(permission.selection, permission.rows)
                or cancel.is_set() or monotonic() >= permission.until):
            raise Stop("沒有符合這三筆的有效確認。")
        # All discovery passes finish before the first mutation. If anything is
        # ambiguous, do not submit a partial set of known matches.
        allowed = permission.before
        indexed = tuple(enumerate(permission.rows))
        for i, row in indexed:
            if cancel.is_set():
                raise Stop("已停止，後續項目未送出。")
            log(f"重新核對帳戶與剩餘目標   •   {i+1} / 3")
            data = inventory(remote, log, cancel)
            _preflight(remote, permission, indexed[i:], allowed, data, cancel)
            progress(i, "準備送出與驗證")
            if cancel.is_set() or remote.account != permission.account or monotonic() >= permission.until:
                raise Stop("送出前已取消、帳戶改變或授權逾時。")
            pending = row.title
            remote.delete_one(row, permission)
            # Don't skip the read-only postcheck if Stop was pressed in flight.
            try:
                remote.read(row.id)
            except MissingRow:
                pass
            else:
                raise Stop("此 UUID 仍可查到，未重送刪除。")
            allowed = allowed - {row.id}
            class Audit:
                @staticmethod
                def is_set():
                    return False
            after = inventory(remote, log, Audit())
            if (permission.account != remote.account or frozenset(after) != allowed):
                raise Stop("核對結果與預期有差異，停止後續操作，請檢查雲端清單。")
            done.append(row.title)
            pending = ""
            progress(i, "已核對移除")
        return Report(tuple(done), "", f"已核對 3 筆均從可見紀錄移除，另 {len(allowed)} 筆可見 UUID 與初始清單一致。")
    except Exception as e:
        return Report(tuple(done), pending, friendly(e))
