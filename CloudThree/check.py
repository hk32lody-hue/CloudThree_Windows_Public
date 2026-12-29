"""Run all offline tests, with socket connections blocked for the test process."""
import os
import sys
import unittest
from pathlib import Path


def offline(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "webbrowser.open",
                 "os.startfile", "subprocess.Popen"):
        raise AssertionError("Network, sign-in and subprocesses are disabled in offline tests")


if __name__ == "__main__":
    path = str(Path(__file__).resolve().parent)
    sys.path.insert(0, path)
    sys.addaudithook(offline)
    suite = unittest.defaultTestLoader.discover(path)
    tests = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if tests.wasSuccessful() else 1)
