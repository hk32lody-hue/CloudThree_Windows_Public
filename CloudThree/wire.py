"""Bounded, read-only protobuf codec for Cloud ThreadService discovery.

Field numbers follow openai/codex, codex-rs/cloud-client/src/{discovery,
activation_wire,wire}.rs. Only metadata required for selection is decoded.
No previews, turns, or unhandled fields are returned. No transport or I/O.
"""
from __future__ import annotations

from dataclasses import dataclass
import re


class WireError(ValueError):
    """Invalid or ambiguous Cloud metadata. Never include payloads in messages."""


@dataclass(frozen=True, slots=True, repr=False)
class Row:
    id: str
    title: str
    created: int
    updated: int
    archived: bool
    origin: str = ""
    source: str = ""
    session: str = ""
    parent: str = ""
    fork: str = ""
    project: str = ""
    status: str = "unknown"
    scope: int = 0
    ephemeral: bool = False
    subagent: bool = False
    spawn_parent: str = ""
    recency: int = 0


_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
_LIMIT = 100
_MAX_MESSAGE = 16 * 1024 * 1024
_MAX_CURSOR = 8192
_MAX_TIMESTAMP = 253402300799  # last UTC second in year 9999


def _uuid(value: str) -> str:
    if not isinstance(value, str) or not _UUID.fullmatch(value):
        raise WireError("Invalid thread UUID")
    return value


def _archived(value: bool) -> bool:
    if type(value) is not bool:
        raise WireError("Invalid archive flag")
    return value


def _cursor(value: str) -> bytes:
    if (not isinstance(value, str) or len(value) > _MAX_CURSOR
            or (value and (not value.strip() or not value.isprintable()))):
        raise WireError("Invalid page cursor")
    try:
        data = value.encode("utf-8")
    except UnicodeError:
        raise WireError("Invalid cursor encoding") from None
    if len(data) > _MAX_CURSOR:
        raise WireError("Oversized page cursor")
    return data


def _varint(n: int) -> bytes:
    v = bytearray()
    while n >= 128:
        v.append((n & 127) | 128)
        n >>= 7
    v.append(n)
    return bytes(v)


def _first(data: bytes) -> bytes:
    return b"\x0a" + _varint(len(data)) + data


def id_request(thread_id: str) -> bytes:
    return _first(_uuid(thread_id).encode("ascii"))


def list_request(archived: bool, cursor: str = "") -> bytes:
    """UpdatedAt desc, explicit archived bit and an empty all-originators list."""
    c = _cursor(cursor)
    return ((_first(c) if c else b"") + b"\x10" + _varint(_LIMIT)
            + b"\x18\x02\x20\x02\x28" + bytes([_archived(archived)]) + b"\x32\x00")


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    n = 0
    for i in range(10):
        if pos >= len(buf):
            raise WireError("Truncated integer")
        b = buf[pos]
        pos += 1
        if i == 9 and b > 1:
            raise WireError("Integer overflow")
        n |= (b & 127) << (i * 7)
        if b < 128:
            if i and not b:
                raise WireError("Non-minimal integer")
            return n, pos
    raise WireError("Invalid integer")


def _fields(buf: bytes):
    if not isinstance(buf, bytes) or len(buf) > _MAX_MESSAGE:
        raise WireError("Invalid message size or type")
    pos = 0
    count = 0
    while pos < len(buf):
        count += 1
        if count > 8192:
            raise WireError("Too many fields")
        key, pos = _read_varint(buf, pos)
        tag, kind = key >> 3, key & 7
        if tag < 1 or tag > 536870911 or 19000 <= tag <= 19999:
            raise WireError("Invalid field number")
        if kind == 0:
            value, pos = _read_varint(buf, pos)
        else:
            if kind == 2:
                length, pos = _read_varint(buf, pos)
            elif kind in (1, 5):
                length = 8 if kind == 1 else 4
            else:
                raise WireError("Unsupported wire type")
            if length > len(buf) - pos:
                raise WireError("Truncated field")
            value = buf[pos:pos + length]
            pos += length
        yield tag, kind, value


def _message(buf: bytes, *, strings=(), numbers=(), required=(), closed=False):
    """Reject duplicates and wrong types on every field used by the codec."""
    out = {}
    for tag, kind, value in _fields(buf):
        if tag in strings:
            expected = 2
        elif tag in numbers:
            expected = 0
        elif not closed:
            continue
        else:
            raise WireError("Unknown oneof variant")
        if tag in out or kind != expected:
            raise WireError("Duplicate or mistyped field")
        out[tag] = value
    if any(tag not in out for tag in required):
        raise WireError("Missing required field")
    return out


def _text(fields, tag: int, limit: int = 4096) -> str:
    raw = fields.get(tag, b"")
    if len(raw) > limit:
        raise WireError("Oversized metadata")
    try:
        value = raw.decode("utf-8", "strict")
    except UnicodeError:
        raise WireError("Invalid metadata encoding") from None
    if "\x00" in value:
        raise WireError("Invalid metadata character")
    return value


def _flag(value: int) -> bool:
    if value not in (0, 1):
        raise WireError("Malformed boolean")
    return bool(value)


def _timestamp(n: int) -> int:
    if not 0 <= n <= _MAX_TIMESTAMP:
        raise WireError("Invalid timestamp")
    return n


def _oneof(buf: bytes, *, messages=(), numbers=()):
    fields = _message(buf, strings=messages, numbers=numbers, closed=True)
    if len(fields) != 1:
        raise WireError("Ambiguous oneof")
    return next(iter(fields.items()))


def _status(buf: bytes) -> str:
    tag, content = _oneof(buf, messages=(1, 2, 3, 4))
    _message(content)
    return {1: "notLoaded", 2: "idle", 3: "systemError", 4: "active"}[tag]


def _source(buf: bytes) -> tuple[bool, str]:
    kind, content = _oneof(buf, numbers=(1,), messages=(2, 3))
    if kind == 1:
        return False, ""
    if kind == 2:
        _text(_message(content, strings=(1,)), 1)
        return False, ""
    sub = _message(content, strings=(1,), required=(1,))[1]
    variant, data = _oneof(sub, numbers=(1,), messages=(2, 3))
    if variant != 2:
        if variant == 3:
            _text(_message(data, strings=(1,)), 1)
        return True, ""
    spawn = _message(data, strings=(1,), required=(1,))[1]
    parent = _text(_message(spawn, strings=(5,), required=(5,)), 5)
    return True, _uuid(parent)


def _row(buf: bytes, archived: bool) -> Row:
    f = _message(buf, strings=(11, 14, 17, 18, 19, 22, 27, 28, 29, 30),
                 numbers=(5, 9, 24, 32, 34), required=(5, 14, 32))
    subagent, spawn_parent = _source(f[28]) if 28 in f else (False, "")
    fork = _text(f, 11)
    parent = _text(f, 19)
    if 11 in f:
        _uuid(fork)
    if 19 in f:
        _uuid(parent)
    if parent and spawn_parent and parent != spawn_parent:
        raise WireError("Conflicting parent metadata")
    scope = f.get(34, 0)
    if scope not in (0, 1, 2) or (scope == 2 and not fork):
        raise WireError("Unknown or incomplete listing scope")
    return Row(
        id=_uuid(_text(f, 14)), title=_text(f, 17, 65536),
        created=_timestamp(f[5]), updated=_timestamp(f[32]), archived=archived,
        origin=_text(f, 18), source=_text(f, 30), session=_text(f, 27),
        parent=parent, fork=fork, project=_text(f, 22),
        status=_status(f[29]) if 29 in f else "unknown",
        scope=scope, ephemeral=_flag(f.get(9, 0)), subagent=subagent,
        spawn_parent=spawn_parent, recency=_timestamp(f.get(24, 0)))


def parse_page(payload: bytes, archived: bool) -> tuple[list[Row], str]:
    """Archive on list rows is the requested filter. Recheck via parse_read."""
    _archived(archived)
    f = _message(payload, strings=(1, 2, 3), required=(1,))
    cursor = _text(f, 2, _MAX_CURSOR)
    _cursor(cursor)
    rows = []
    seen = set()
    for tag, kind, item in _fields(f[1]):
        if tag != 1 or kind != 2 or len(rows) >= _LIMIT:
            raise WireError("Malformed or oversized page")
        row = _row(item, archived)
        if row.id in seen:
            raise WireError("Duplicate page entry")
        seen.add(row.id)
        rows.append(row)
    return rows, cursor


def parse_read(payload: bytes) -> Row:
    f = _message(payload, strings=(1,), numbers=(3, 4), required=(1, 3))
    if 4 in f:
        _flag(f[4])
    return _row(f[1], _flag(f[3]))
