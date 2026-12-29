"""Off-screen UI checks. Never touches a signed-in account or a live service."""
from dataclasses import replace
import gc
import threading
import time
import unittest
from unittest.mock import patch
import main
import engine


class UiTests(unittest.TestCase):
    def setUp(self):
        gc.collect()
        self.root=main.tk.Tk()
        self.root.withdraw()
        self.app=main.App(self.root)
        self.addCleanup(self.finish)
        self.guard=patch.object(main.deps,"ensure",side_effect=AssertionError("online path used"))
        self.check=self.guard.start()
        self.addCleanup(self.guard.stop)

    def finish(self):
        self.assertFalse(self.check.called)
        for req in self.root.tk.call("after","info"):
            self.root.after_cancel(req)
        self.root.destroy()
        self.app = None
        self.root = None
        gc.collect()

    def pump(self):
        end=time.monotonic()+4
        while self.app.busy and time.monotonic() < end:
            self.root.update()
            time.sleep(.01)
        self.root.update_idletasks()
        self.assertFalse(self.app.busy)

    def unlock(self):
        a=self.app
        self.assertEqual(a.go["state"], "disabled")
        for var in a.checks:
            var.set(True)
        a.ack.set(True)
        a.phrase.set(engine.PHRASE)
        a.validate()

    def test_demo_cancel_and_complete(self):
        a=self.app
        a.offline()
        self.pump()
        self.assertTrue(a.demo)
        self.assertTrue(a.review.ready)
        fake=a.remote
        self.unlock()
        self.assertEqual(a.go["state"],"normal")
        with patch.object(main.messagebox,"askyesno",return_value=False):
            a.go.invoke()
        self.assertEqual(len(fake.example),4)
        self.assertEqual(a.go["state"],"disabled")
        self.unlock()
        with patch.object(main.messagebox,"askyesno",return_value=True):
            a.go.invoke()
            self.pump()
        self.assertEqual(len(fake.example),1)
        self.assertIsNone(a.remote)
        self.assertTrue(a.head["text"].startswith("演練結束"))

    def test_unmatched_time_requires_link(self):
        a=self.app
        x=main.Example()
        key=next(k for k,v in x.example.items() if v.title=="maple")
        x.example[key]=replace(x.example[key],updated=x.example[key].updated+7200)
        a.review=engine.scan(x,lambda t:None,threading.Event(),engine.DEMO)
        a.display()
        self.root.update_idletasks()
        self.assertEqual(len(a.link_entries),1)
        self.unlock()
        self.assertEqual(a.go["state"],"disabled")
        a.links[1].set("https://chatgpt.com/local/"+key)
        a.validate()
        self.assertEqual(a.go["state"],"normal")
        a.idle_screen()
        self.assertFalse(a.links[1].get())

    def test_missing_row_does_not_offer_execution(self):
        a=self.app
        x=main.Example()
        del x.example[engine.SAMPLE_ID]
        a.review=engine.scan(x,lambda t:None,threading.Event(),engine.DEMO)
        a.display()
        self.unlock()
        self.assertEqual(a.go["state"],"disabled")

    def test_cancel_before_sign_in(self):
        for entries, (title, stamp) in zip(self.app.target_fields, engine.SAMPLE_ROWS):
            entries[0].insert(0,title)
            entries[1].insert(0,stamp)
        self.app.target_fields[0][2].insert(0,"https://chatgpt.com/c/"+engine.SAMPLE_ID)
        with patch.object(main.messagebox,"askokcancel",return_value=False) as confirm:
            self.app.go.invoke()
            confirm.assert_called_once()
        self.assertIsNone(self.app.remote)
        self.assertFalse(self.app.busy)

    def test_empty_form_does_not_connect(self):
        with patch.object(main.messagebox,"askokcancel") as confirm:
            self.app.go.invoke()
            confirm.assert_not_called()
        self.assertFalse(self.app.busy)
        self.assertIsNone(self.app.remote)

    def test_inputs_are_discarded_when_switching_to_demo(self):
        a=self.app
        self.assertTrue(all(e.get()=="" for row in a.target_fields for e in row))
        a.target_fields[0][0].insert(0,"未提交的輸入內容")
        a.back.invoke()
        self.pump()
        self.assertEqual(a.target_fields,[])
        self.assertEqual(a.review.selection,engine.DEMO)
        a.idle_screen()
        self.assertTrue(all(e.get()=="" for row in a.target_fields for e in row))
