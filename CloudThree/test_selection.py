"""以合成資料驗證每次輸入的目標。僅使用記憶體中的模擬服務。"""
from dataclasses import replace
from threading import Event
import unittest

import engine
from access import Stop
from test_engine import MemoryCloud, stamp, uid
from wire import Row


def link(number):
    return "https://chatgpt.com/c/" + uid(number)


def inputs():
    return [
        ["Luna", "2004-02-29 09:00", link(501)],
        ["紙船練習", "2004-03-01 10:15", ""],
        ["雲朵圖鑑", "2004-03-02 11:30", ""],
    ]


def records():
    rows = []
    for n, (name, when, _) in enumerate(inputs(), 501):
        t = stamp(when)
        rows.append(Row(uid(n), name, t - 60, t + 30, n == 502,
                        source="user", status="idle", session=uid(n + 100)))
    return rows


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.remote = MemoryCloud(records())
        self.cancel = Event()
        self.log = []

    def scan(self, fields):
        selection = engine.from_inputs(fields)
        return engine.scan(self.remote, self.log.append, self.cancel, selection)

    def approve(self, review, links=("", "", "")):
        return engine.approve(review, (True,) * 3, links, engine.PHRASE, True)

    def test_requires_three_complete_distinct_titles(self):
        for fields in ([], inputs()[:2], inputs() + inputs()[:1]):
            with self.subTest(count=len(fields)), self.assertRaises(Stop):
                engine.from_inputs(fields)
        for name in ("", "  ", " 前綴", "後綴 ", "紙\n船", "遮\u202e蔽",
                     "字" * 161, "Luna", "LUNA", "ｌｕｎａ"):
            fields = inputs()
            fields[2][0] = name
            with self.subTest(name=name), self.assertRaises(Stop):
                engine.from_inputs(fields)

    def test_requires_valid_calendar_minutes(self):
        for bad in ("", "2003-02-29 09:00", "2004-02-29 24:00", "2004-02-29 00:60",
                    "2004-2-29 09:00", "2004-02-29 09:00:00", "2004-02-29T01:00Z"):
            fields = inputs()
            fields[0][1] = bad
            with self.subTest(stamp=bad), self.assertRaises(Stop):
                engine.from_inputs(fields)

    def test_accepts_private_links_but_requires_first_one(self):
        fields = inputs()
        fields[1][2] = "https://chatgpt.com/local/" + uid(502)
        fields[2][2] = "codex://threads/" + uid(503)
        expected = (uid(501), uid(502), uid(503))
        self.assertEqual(engine.from_inputs(fields).pins, expected)
        fields[0][2] = "  "
        with self.assertRaises(Stop):
            engine.from_inputs(fields)

    def test_invalid_links_fail_before_scan_even_when_optional(self):
        for value in (uid(501), "https://chatgpt.com/c/invalid", link(501) + "/",
                      link(501) + "?q=value", link(501) + "#fragment", link(501) + "?",
                      "http://chatgpt.com/c/" + uid(501),
                      "https://chatgpt.com/share/" + uid(501),
                      "https://chatgpt.com.example.invalid/c/" + uid(501),
                      "https://person@chatgpt.com/c/" + uid(501)):
            for i in (0, 2):
                fields = inputs()
                fields[i][2] = value.replace(uid(501), uid(501 + i))
                with self.subTest(link=value, index=i), self.assertRaises(Stop):
                    engine.from_inputs(fields)

    def test_rejects_same_id_across_different_url_forms(self):
        fields = inputs()
        fields[1][2] = link(502)
        fields[2][2] = "codex://threads/" + uid(502)
        with self.assertRaises(Stop):
            engine.from_inputs(fields)

    def test_explicit_selection_survives_input_edits_and_interleaved_scans(self):
        fields = inputs()
        first = self.scan(fields)
        self.assertTrue(first.ready)
        self.assertEqual(first.selection.pins, (uid(501), "", ""))
        self.assertEqual(tuple(m.row.archived for m in first.matches), (False, True, False))
        fields[1][2] = link(599)
        second = self.scan(fields)
        self.assertFalse(second.ready)
        self.assertTrue(second.matches[1].issue)
        with self.assertRaises(Stop):
            self.approve(second)
        with self.assertRaises(Stop):
            self.approve(replace(first, selection=second.selection))
        permission = self.approve(first)
        self.assertEqual(permission.selection, engine.from_inputs(inputs()))
        self.assertEqual([r.id for r in permission.rows], [uid(501), uid(502), uid(503)])
        self.assertEqual(self.remote.writes, [])

    def test_exact_pin_cannot_override_ambiguous_remote_titles(self):
        duplicate = replace(self.remote.rows[uid(501)], id=uid(504), title="ｌｕｎａ",
                            archived=True, session=uid(604))
        self.remote.rows[duplicate.id] = duplicate
        review = self.scan(inputs())
        self.assertFalse(review.ready)
        self.assertTrue(review.matches[0].issue)
        with self.assertRaises(Stop):
            self.approve(review)
        self.assertEqual(self.remote.writes, [])

    def test_time_must_be_between_creation_and_last_update_even_with_pin(self):
        for when in ("2004-02-29 08:58", "2004-02-29 09:01"):
            fields = inputs()
            fields[0][1] = when
            review = self.scan(fields)
            with self.subTest(when=when), self.assertRaises(Stop):
                self.approve(review)

    def test_changed_times_require_links_only_for_unpinned_rows(self):
        for key, row in self.remote.rows.items():
            self.remote.rows[key] = replace(row, updated=row.updated + 3600)
        fields = inputs()
        fields[2][2] = link(503)
        review = self.scan(fields)
        self.assertTrue(review.ready)
        self.assertEqual([m.need_link for m in review.matches], [False, True, False])
        for value in ("", link(501), link(502) + "?", link(502) + "#", link(502) + "?q=value",
                      "https://chatgpt.com/share/" + uid(502)):
            with self.subTest(value=value), self.assertRaises(Stop):
                self.approve(review, ("", value, ""))
        permission = self.approve(review, ("", link(502), ""))
        self.assertEqual(permission.rows[1].id, uid(502))
        self.assertEqual(self.remote.writes, [])

    def test_post_review_change_stops_before_first_simulated_write(self):
        permission = self.approve(self.scan(inputs()))
        row = self.remote.rows[uid(503)]
        self.remote.rows[row.id] = replace(row, updated=row.updated + 60)
        report = engine.execute(self.remote, permission, self.log.append, self.cancel,
                                lambda *_: None)
        self.assertFalse(report.completed)
        self.assertFalse(report.uncertain)
        self.assertEqual(self.remote.writes, [])
