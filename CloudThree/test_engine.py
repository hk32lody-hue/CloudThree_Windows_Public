"""僅用記憶體中的模擬清單驗證核對流程。全程不建立網路連線。"""
from dataclasses import replace
from datetime import datetime
from threading import Event
import unittest
from unittest.mock import patch

import engine as e
from access import Stop
from cloud import MissingRow
from wire import Row, WireError


def uid(n):
    return f"00000000-0000-4000-8000-{n:012x}"


def stamp(value):
    return int(datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=e.TPE).timestamp())


def fixtures():
    result = []
    for i, (title, when) in enumerate(e.SAMPLE_ROWS):
        t = stamp(when)
        result.append(Row(e.SAMPLE_ID if not i else uid(i), title, t - 100, t + 45, i != 1,
                          origin="codex_cloud", source="user", session=uid(i + 100),
                          status="idle"))
    result[0] = replace(result[0], updated=stamp("2001-01-05 15:00") + 10)
    for i in range(3, 9):
        result.append(replace(result[0], id=uid(i), title=f"保留 {i}",
                              session=uid(i + 100), archived=bool(i % 2)))
    return result


class MemoryCloud:
    """Expose only the engine's four required operations. No real cloud client."""
    def __init__(self, rows):
        self.rows = {r.id: r for r in rows}
        self.account = "test-workspace"
        self.events = []
        self.writes = []
        self.hook = lambda step, key: None

    def page(self, archived, cursor):
        self.events.append(("page", archived, cursor))
        self.hook("page", (archived, cursor))
        rows = [r for r in self.rows.values() if r.archived is archived]
        i = int(cursor or 0)
        return rows[i:i+2], str(i+2) if i+2 < len(rows) else ""

    def read(self, key):
        self.events.append(("read", key))
        self.hook("read", key)
        if key not in self.rows:
            raise MissingRow("模擬查無此筆")
        return self.rows[key]

    def delete_one(self, row, permission):
        self.events.append(("send", row.id))
        self.writes.append(row.id)
        self.hook("send", row.id)
        del self.rows[row.id]
        self.hook("committed", row.id)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(e, "monotonic", return_value=100.0))
        self.rows = fixtures()
        self.keys = [r.id for r in self.rows[:3]]
        self.names = tuple(r.title for r in self.rows[:3])
        self.remote = MemoryCloud(self.rows)
        self.cancel = Event()
        self.logs = []
        self.progress = []

    def scan(self):
        return e.scan(self.remote, self.logs.append, self.cancel, e.DEMO)

    def permit(self, review=None, **kwargs):
        args = dict(checked=(True, True, True), links=("", "", ""),
                    phrase=e.PHRASE, no_side_chats=True)
        return e.approve(review or self.scan(), **(args | kwargs))

    def execute(self, permit, progress=None):
        return e.execute(self.remote, permit, self.logs.append, self.cancel,
                         progress or (lambda i, s: self.progress.append((i, s))))

    def blocked(self, permit):
        result = self.execute(permit)
        self.assertFalse(result.completed)
        self.assertFalse(result.uncertain)
        self.assertTrue(result.note)
        self.assertEqual(self.remote.writes, [])

    def test_multiple_pages_in_both_states_and_postcheck_each(self):
        review = self.scan()
        self.assertTrue(review.ready)
        self.assertEqual(review.before, frozenset(r.id for r in self.rows))
        self.assertEqual([m.need_link for m in review.matches], [False] * 3)
        self.assertEqual(self.remote.writes, [])
        for flag in (True, False):
            self.assertIn(("page", flag, "2"), self.remote.events)
        self.remote.events.clear()
        result = self.execute(self.permit(review))
        self.assertEqual(result.completed, self.names)
        self.assertFalse(result.uncertain)
        self.assertEqual(self.remote.writes, self.keys)
        self.assertEqual(self.remote.rows, {r.id: r for r in self.rows[3:]})
        self.assertEqual([i for i, _ in self.progress], [0, 0, 1, 1, 2, 2])
        events = self.remote.events
        for i, key in enumerate(self.keys):
            pos = events.index(("send", key))
            self.assertEqual(events[pos+1], ("read", key))
            start = events.index(("send", self.keys[i-1]))+2 if i else 0
            for remaining in self.keys[i:]:
                self.assertIn(("read", remaining), events[start:pos])
            end = events.index(("send", self.keys[i+1])) if i < 2 else len(events)
            for flag in (True, False):
                self.assertIn(("page", flag, ""), events[pos+2:end])

    def test_no_missing_duplicate_or_similar_names(self):
        for title in ("maple", " MAPLE ", "ＭＡＰＬＥ", "orchid"):
            with self.subTest(title=title):
                self.remote = MemoryCloud(self.rows + [replace(self.rows[4], id=uid(99), title=title)])
                self.assertFalse(self.scan().ready)
                with self.assertRaises(Stop):
                    self.permit()
                self.assertEqual(self.remote.writes, [])
        self.remote = MemoryCloud(self.rows[1:])
        self.assertFalse(self.scan().ready)
        self.remote = MemoryCloud([replace(self.rows[0], id=uid(51))] + self.rows[1:])
        self.assertFalse(self.scan().ready)
        self.remote = MemoryCloud([replace(self.rows[0], title="ORCHID")] + self.rows[1:])
        self.assertFalse(self.scan().ready)

    def test_timestamp_boundaries_and_changed_link(self):
        row = self.rows[1]
        t = stamp(e.SAMPLE_ROWS[1][1])
        self.assertEqual(e.minute(t + 59), "2001-01-02 11:00")
        for attrs in (dict(updated=t-1), dict(created=t+60, updated=t+120)):
            self.remote.rows[row.id] = replace(row, **attrs)
            self.assertFalse(self.scan().ready)
        self.remote.rows[row.id] = replace(row, updated=t+60)
        review = self.scan()
        self.assertTrue(review.matches[1].need_link)
        for value in ("", "https://chatgpt.com/c/" + e.SAMPLE_ID, "https://chatgpt.com/share/" + row.id,
                      "https://chatgpt.com.example/c/" + row.id, "http://chatgpt.com/c/" + row.id,
                      "https://chatgpt.com/c/" + row.id + "?x=1", "https://a@chatgpt.com/c/" + row.id,
                      "https://chatgpt.com/c/" + row.id + "#x",
                      "\x00https://chatgpt.com/c/" + row.id, "codex://threads/" + e.SAMPLE_ID):
            with self.subTest(link=value), self.assertRaises(Stop):
                self.permit(review, links=("", value, ""))
        for prefix in ("https://chatgpt.com/c/", "https://chatgpt.com/local/", "codex://threads/"):
            self.assertEqual(self.permit(review, links=("", prefix + row.id, "")).rows[1].id, row.id)
        self.assertEqual(self.remote.writes, [])

    def test_missing_session_or_malformed_timestamps(self):
        for attrs in (dict(session=" "), dict(created=0), dict(updated=1)):
            self.remote.rows[uid(3)] = replace(self.rows[3], **attrs)
            with self.subTest(attrs=attrs), self.assertRaises(Stop):
                self.scan()
        self.assertFalse(self.remote.writes)

    def test_disallowed_targets(self):
        for attrs in (dict(source=""), dict(source="aeon_child"), dict(project="p"),
                      dict(parent=uid(90)), dict(fork=uid(91)), dict(spawn_parent=uid(92)),
                      dict(subagent=True), dict(scope=2), dict(ephemeral=True),
                      dict(status="active"), dict(status="unknown")):
            with self.subTest(attrs=attrs):
                self.remote.rows[e.SAMPLE_ID] = replace(self.rows[0], **attrs)
                self.assertFalse(self.scan().ready)
        self.assertFalse(self.remote.writes)

    def test_parent_fork_and_session_ties_block_before_send(self):
        permit = self.permit()
        for attrs in (dict(parent=e.SAMPLE_ID), dict(fork=e.SAMPLE_ID), dict(spawn_parent=e.SAMPLE_ID),
                      dict(session=e.SAMPLE_ID), dict(session=self.rows[0].session)):
            with self.subTest(attrs=attrs):
                self.remote.rows[uid(4)] = replace(self.rows[4], **attrs)
                self.assertFalse(self.scan().ready)
                self.blocked(permit)
        self.remote = MemoryCloud(self.rows)
        self.remote.rows[e.SAMPLE_ID] = replace(self.rows[0], session=uid(4))
        self.assertFalse(self.scan().ready)

    def test_pagination_failures(self):
        a, b = self.rows[0], self.rows[2]
        for pages in ([([], "next")], [([a], "same"), ([b], "same")],
                      [([a], "next"), ([a], "")], [([a], "x"*8193)],
                      [([self.rows[1]], "")], [([a], ""), ([replace(a, archived=False)], "")]):
            with self.subTest(pages=pages), patch.object(self.remote, "page", side_effect=pages):
                with self.assertRaises(Stop):
                    self.scan()
        for attr in ("MAX_PAGES", "MAX_ROWS"):
            with self.subTest(attr=attr), patch.object(e, attr, 1), self.assertRaises(Stop):
                self.scan()
        self.assertEqual(self.remote.writes, [])

    def test_scan_readback_account_cancellation(self):
        with patch.object(self.remote, "read", return_value=self.rows[4]), self.assertRaises(Stop):
            self.scan()
        with patch.object(self.remote, "read", side_effect=MissingRow("找不到")), self.assertRaises(Stop):
            self.scan()
        def switch(step, key):
            if step == "read":
                self.remote.account = "another-workspace"
        self.remote.hook = switch
        with self.assertRaises(Stop):
            self.scan()
        self.cancel.set()
        with self.assertRaises(Stop):
            self.scan()
        self.assertFalse(self.remote.writes)

    def test_confirmation_fields_and_pinned_ids(self):
        review = self.scan()
        for kwargs in (dict(checked=[True]*2), dict(checked=[True, False, True]),
                       dict(checked=[1]*3), dict(phrase=e.PHRASE+" "), dict(links=[""]),
                       dict(no_side_chats=False), dict(no_side_chats=1)):
            with self.subTest(kwargs=kwargs), self.assertRaises(Stop):
                self.permit(review, **kwargs)
        permit = self.permit(review)
        self.blocked(None)
        self.blocked(replace(permit, rows=permit.rows[::-1]))
        self.blocked(replace(permit, rows=(permit.rows[0],)*3))
        self.blocked(replace(permit, rows=(replace(permit.rows[0], id=uid(24)), *permit.rows[1:])))
        self.blocked(replace(permit, rows=(*permit.rows[:2], replace(permit.rows[2], id=uid(89)))))

    def test_review_and_approval_expire(self):
        review = self.scan()
        permit = self.permit(review)
        self.assertEqual(permit.until, 400.0)
        self.clock.return_value = 400.0
        self.blocked(permit)
        self.clock.return_value = 699.0
        self.assertEqual(self.permit(review).until, 700.0)
        self.clock.return_value = 700.0
        with self.assertRaises(Stop):
            self.permit(review)
        self.assertFalse(self.remote.writes)

    def test_every_remaining_row_checked_before_first_send(self):
        permit = self.permit()
        last = self.rows[2]
        for change in (dict(source="other"), dict(status="active"), dict(archived=False),
                       dict(updated=last.updated+1), dict(project="unexpected")):
            with self.subTest(change=change):
                self.remote.rows[last.id] = replace(last, **change)
                self.blocked(permit)
        self.remote.rows[last.id] = last
        self.remote.account = "other"
        self.blocked(permit)
        self.remote.account = permit.account
        self.remote.rows.pop(uid(5))
        self.blocked(permit)
        self.remote.rows[uid(53)] = replace(self.rows[5], id=uid(53))
        self.blocked(permit)

    def test_preflight_read_failure_expiry_and_cancellation(self):
        permit = self.permit()
        for fail in ("clock", "account", "cancel", "missing", "timeout"):
            def changed(step, key):
                if step != "read" or key != self.keys[2]:
                    return
                if fail == "clock":
                    self.clock.return_value = permit.until
                elif fail == "account":
                    self.remote.account = "other"
                elif fail == "cancel":
                    self.cancel.set()
                elif fail == "missing":
                    raise MissingRow("找不到")
                else:
                    raise TimeoutError("never expose details")
            with self.subTest(fail=fail):
                self.remote = MemoryCloud(self.rows)
                self.remote.hook = changed
                self.clock.return_value = 100
                self.cancel.clear()
                self.blocked(permit)

    def test_cancel_in_progress_before_dispatch(self):
        permit = self.permit()
        for cancel in (lambda *_: self.cancel.set(),
                       lambda *_: setattr(self.clock, "return_value", permit.until),
                       lambda *_: setattr(self.remote, "account", "other")):
            self.cancel.clear()
            self.clock.return_value = 100
            self.remote = MemoryCloud(self.rows)
            result = self.execute(permit, cancel)
            self.assertEqual(self.remote.writes, [])
            self.assertFalse(result.completed)
            self.assertFalse(result.uncertain)

    def test_cancel_in_flight_still_audits_but_sends_no_more(self):
        permit = self.permit()
        def stop(step, key):
            if step == "committed":
                self.cancel.set()
        self.remote.hook = stop
        report = self.execute(permit)
        self.assertEqual(self.remote.writes, [e.SAMPLE_ID])
        self.assertEqual(report.completed, ("orchid",))
        self.assertFalse(report.uncertain)
        self.assertEqual(self.remote.events[-1][0], "page")

    def test_timeout_at_any_write_no_retry(self):
        permit = self.permit()
        for index, key in enumerate(self.keys):
            for phase in ("send", "committed"):
                self.remote = MemoryCloud(self.rows)
                def timeout(step, current):
                    if step == phase and key == current:
                        raise TimeoutError("sensitive test details")
                self.remote.hook = timeout
                with self.subTest(index=index, phase=phase):
                    result = self.execute(permit)
                    self.assertEqual(result.completed, self.names[:index])
                    self.assertEqual(result.uncertain, self.names[index])
                    self.assertNotIn("sensitive", result.note)
                    self.assertEqual(self.remote.writes, self.keys[:index+1])
                    self.assertEqual(key in self.remote.rows, phase == "send")

    def test_postcheck_requires_absence_and_all_other_ids(self):
        permit = self.permit()
        for problem in ("still-readable", "audit-failure", "account", "new-id",
                        "lost-id", "in-list-only", "read-error"):
            self.remote = MemoryCloud(self.rows)
            def inconsistent(step, key):
                if not self.remote.writes:
                    return
                if step == "committed":
                    if problem == "still-readable":
                        self.remote.rows[e.SAMPLE_ID] = self.rows[0]
                    if problem == "account":
                        self.remote.account = "other"
                    if problem == "lost-id":
                        self.remote.rows.pop(uid(7))
                    if problem == "new-id":
                        self.remote.rows[uid(70)] = replace(self.rows[7], id=uid(70))
                if step == "page":
                    if problem == "audit-failure":
                        raise WireError("private details")
                    if problem == "in-list-only":
                        self.remote.rows[e.SAMPLE_ID] = self.rows[0]
                if step == "read" and problem == "read-error":
                    raise Stop("讀取失敗")
            self.remote.hook = inconsistent
            with self.subTest(problem=problem):
                report = self.execute(permit)
                self.assertEqual(report.completed, ())
                self.assertEqual(report.uncertain, "orchid")
                self.assertEqual(self.remote.writes, [e.SAMPLE_ID])
                self.assertNotIn("private", report.note)

    def test_changed_ownership_after_one_stops_before_next(self):
        permit = self.permit()
        def change(step, key):
            if step == "committed" and key == e.SAMPLE_ID:
                self.remote.rows[uid(2)] = replace(self.rows[2], source="other")
        self.remote.hook = change
        report = self.execute(permit)
        self.assertEqual(report.completed, ("orchid",))
        self.assertEqual(self.remote.writes, [e.SAMPLE_ID])
        self.assertFalse(report.uncertain)


if __name__ == "__main__":
    unittest.main()
