"""Offline synthetic fixtures only. Run with python -B -m unittest test_wire."""
from dataclasses import FrozenInstanceError
import unittest

from wire import Row, WireError, id_request, list_request, parse_page, parse_read


ID1 = "00000000-0000-8000-b567-000000000001"
ID2 = "00000000-0000-7000-8000-000000000002"


def v(n):
    if n < 128:
        return bytes([n])
    return bytes([128 | (n & 127)]) + v(n >> 7)


def num(tag, value):
    return v(tag * 8) + v(value)


def field(tag, data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return v(8 * tag + 2) + v(len(data)) + data


def item(uid=ID1):
    return field(14, uid) + num(5, 1700000000) + num(32, 1700000020)


def page(*items):
    return field(1, b"".join(field(1, row) for row in items))


def read(row, flag=1):
    return field(1, row) + num(3, flag)


class WireTests(unittest.TestCase):
    def test_request_fixtures(self):
        self.assertEqual(list_request(False), bytes.fromhex("10641802200228003200"))
        self.assertEqual(list_request(True, "abc"), bytes.fromhex("0a0361626310641802200228013200"))
        self.assertEqual(id_request(ID1), b"\x0a\x24" + ID1.encode("ascii"))
        for bad in (None, 0, 1, "false"):
            self.assertRaises(WireError, list_request, bad)
            self.assertRaises(WireError, parse_page, page(), bad)

    def test_ids(self):
        for bad in ("", ID1.upper(), ID1 + "\n", ID1.replace("-", ""),
                    ID1.replace("-b567", "-4567"), "0" * 36, "{" + ID2 + "}"):
            self.assertRaises(WireError, id_request, bad)
            self.assertRaises(WireError, parse_read, read(item(bad)))

    def test_cursor_limits(self):
        for bad in ("x" * 8193, "頁" * 3000, "abc\x00", " ", "\t", "ab\r"):
            self.assertRaises(WireError, list_request, False, bad)
            self.assertRaises(WireError, parse_page, page() + field(2, bad), False)
        self.assertRaises(WireError, parse_page, page() + field(2, b"\xfe"), True)
        self.assertRaises(WireError, list_request, True, "\ud800")
        c = "x" * 8192
        self.assertEqual(parse_page(page() + field(2, c), False), ([], c))

    def test_row_metadata(self):
        source = field(2, field(1, "cloud"))
        raw = (item() + field(17, "測試 A") + field(18, "codex_cloud")
               + field(30, "user") + field(27, "sample-session")
               + field(29, field(2, b"")) + field(28, source) + num(34, 1)
               + field(22, "example") + num(24, 1700000070) + num(9, 0))
        expected = Row(ID1, "測試 A", 1700000000, 1700000020, True,
                       "codex_cloud", "user", "sample-session", "", "",
                       "example", "idle", 1, False, False, "", 1700000070)
        self.assertEqual(parse_read(read(raw) + num(4, 0)), expected)
        rows, cursor = parse_page(page(raw, item(ID2)) + field(2, "opaqueC==") + field(3, "back"), True)
        self.assertEqual(rows[0], expected)
        self.assertEqual(cursor, "opaqueC==")
        self.assertEqual(rows[1].id, ID2)
        self.assertNotIn(expected.title, repr(expected))
        with self.assertRaises(FrozenInstanceError):
            expected.title = "changed"

    def test_optional_and_preview(self):
        raw = item() + field(21, "This must never become the name")
        row = parse_read(read(raw, 0))
        self.assertEqual(row, Row(ID1, "", 1700000000, 1700000020, False))
        self.assertEqual(row.status, "unknown")
        self.assertEqual(parse_page(page(), True), ([], ""))

    def test_relationships(self):
        source = field(3, field(1, field(2, field(1, field(5, ID2)))))
        row = parse_read(read(item() + field(28, source) + field(19, ID2)
                              + field(11, ID2) + num(34, 2) + num(9, 1)))
        self.assertEqual((row.parent, row.fork, row.spawn_parent), (ID2,) * 3)
        self.assertTrue(row.ephemeral and row.subagent and row.scope == 2)
        for bad in (num(34, 2), num(34, 3), field(19, "junk"),
                    field(28, source) + field(19, ID1), field(28, field(3, b"")),
                    field(28, source + num(1, 1)), field(28, field(4, b""))):
            self.assertRaises(WireError, parse_read, read(item() + bad))

    def test_status_oneof(self):
        for i, status in enumerate(("notLoaded", "idle", "systemError", "active"), 1):
            self.assertEqual(parse_read(read(item() + field(29, field(i, b"")))).status, status)
        for bad in (b"", num(2, 1), field(5, b""),
                    field(2, b"") + field(4, b""), field(2, b"\x0a")):
            self.assertRaises(WireError, parse_read, read(item() + field(29, bad)))

    def test_malformed(self):
        for bad in (b"", None, field(1, item()), field(1, item()) + field(3, b"Y"),
                    read(item(), 2), read(item()) + num(3, 1), read(item()) + num(4, 2),
                    read(item()) + field(1, item(ID2)), read(item()) + b"\x00",
                    read(item()) + b"\x13", read(item()) + b"\x81" * 12,
                    read(item()) + b"\x80" * 9 + b"\x32", read(item()) + b"\x10\x80\x00",
                    read(item()) + b"\x10\xff", read(item()) + b"\x12\x02X",
                    read(item()) + num(19000, 0), read(item()) + num(1 << 29, 0),
                    read(item()) + b"\x21\x00", read(item()) + b"\x25\x00"):
            self.assertRaises(WireError, parse_read, bad)
        for bad in (item() + field(17, "1") + field(17, "2"), item() + field(14, ID2),
                    item() + num(9, 2), item() + field(17, b"\xff"),
                    item() + field(17, "a\x00b"), item() + num(17, 1),
                    item() + num(24, 1700000000000), field(14, ID1), num(5, 1) + num(32, 2)):
            self.assertRaises(WireError, parse_read, read(bad))
            self.assertRaises(WireError, parse_page, page(bad), True)

    def test_page_ambiguity(self):
        for bad in (b"", b"\x0a", page() + page(), page(item(), item()),
                    page() + field(2, "a") + field(2, "a"),
                    field(1, field(2, item())), field(1, num(1, 0))):
            self.assertRaises(WireError, parse_page, bad, True)
        rows = [item(f"12345678-1234-8123-b567-{n:012d}") for n in range(101)]
        self.assertEqual(len(parse_page(page(*rows[:100]), False)[0]), 100)
        self.assertRaises(WireError, parse_page, page(*rows), False)

    def test_unknown_fields(self):
        extra = (b"\x21" + bytes(8) + b"\x25" + bytes(4)
                 + field(99, b"\xff") + num(100, 1024))
        self.assertEqual(parse_read(read(item() + extra)), parse_read(read(item())))


if __name__ == "__main__":
    unittest.main()
