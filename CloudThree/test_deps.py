"""離線測試。以記憶體中的測試檔案取代所有下載。"""
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import deps


def packed(*items):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, value in items:
            archive.writestr(name, value)
    return data.getvalue()


class TestDependencies(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.folder)))
        self.enterContext(patch.object(deps, "_runtime", None))
        self.enterContext(patch.object(deps, "_platform_check"))
        self.enterContext(patch.object(deps.http, "build_opener",
                                      side_effect=AssertionError("禁止實際網路連線")))
        self.files = {
            "typing_extensions": packed(("typing_extensions.py", b"TEST=True")),
            "grpcio": packed(("grpc/__init__.py", b"import typing_extensions\nTEST=True")),
            "codex": packed((deps._EXE, b"test-only"), ("other.exe", b"ignore")),
        }
        packages = tuple(p._replace(sha256=hashlib.sha256(self.files[p.name]).hexdigest())
                         for p in deps._PACKAGES)
        self.enterContext(patch.object(deps, "_PACKAGES", packages))
        self.cache = self.folder / "CloudThree" / "Packages"
        self.fetch = self.enterContext(patch.object(deps, "_fetch", side_effect=self.fake_fetch))
        self.orig_path = sys.path[:]
        self.mods = {k: sys.modules.pop(k) for k in list(sys.modules)
                     if k in ("typing_extensions", "grpc") or k.startswith("grpc.")}
        self.addCleanup(self.reset)
        self.log = []

    def fake_fetch(self, url, hosts, limit):
        deps._validate_url(url, hosts)
        if url == deps._CLI_URL:
            return self.files["codex"]
        for pkg in deps._PACKAGES[:2]:
            target = f"https://files.pythonhosted.org/packages/abc/{pkg.filename}"
            if url == f"https://pypi.org/pypi/{pkg.name}/{pkg.version}/json":
                return json.dumps({"urls": [{"filename": pkg.filename, "url": target,
                                  "packagetype": "bdist_wheel",
                                  "digests": {"sha256": pkg.sha256}}]}).encode()
            if url == target:
                return self.files[pkg.name]
        raise AssertionError("非預期的網址")

    def reset(self):
        sys.path[:] = self.orig_path
        for k in ("grpc", "typing_extensions"):
            sys.modules.pop(k, None)
        if deps._runtime is not None:
            deps._runtime.cleanup()
            deps._runtime = None
        sys.modules.update(self.mods)

    def test_consent(self):
        for consent in (False, "yes", 1, None):
            with self.subTest(consent=consent), self.assertRaises(deps.Missing):
                deps.ensure(self.log.append, consent)
        self.fetch.assert_not_called()
        self.assertFalse(self.cache.exists())

    def test_private_import_and_cached_restart(self):
        exe = deps.ensure(self.log.append, True)
        self.assertEqual(self.fetch.call_count, 5)
        self.assertTrue(exe.is_absolute())
        self.assertEqual(exe.read_bytes(), b"test-only")
        self.assertFalse((exe.parent / "other.exe").exists())
        self.assertEqual({p.name for p in self.cache.iterdir()},
                         {pkg.filename for pkg in deps._PACKAGES})
        import grpc
        self.assertTrue(grpc.TEST and grpc.typing_extensions.TEST)
        self.assertTrue(Path(grpc.__file__).is_relative_to(exe.parent / "lib"))
        self.assertEqual(deps.ensure(self.log.append), exe)
        self.reset()
        for k in self.mods:
            sys.modules.pop(k, None)
        self.fetch.reset_mock()
        second = deps.ensure(self.log.append)
        self.assertNotEqual(exe, second)
        self.assertTrue(second.exists())
        self.assertFalse(exe.exists())
        self.fetch.assert_not_called()

    def test_bad_cache_requires_consent(self):
        self.cache.mkdir(parents=True)
        target = self.cache / deps._PACKAGES[0].filename
        target.write_bytes(b"bad cache")
        with self.assertRaises(deps.Missing):
            deps.ensure(self.log.append)
        self.fetch.assert_not_called()
        self.assertEqual(target.read_bytes(), b"bad cache")
        deps.ensure(self.log.append, True)
        self.assertEqual(target.read_bytes(), self.files["typing_extensions"])

    def test_wrong_download_never_unpacked(self):
        self.files["codex"] = packed((deps._EXE, b"unexpected"))
        with self.assertRaisesRegex(deps.SetupError, "SHA-256"):
            deps.ensure(self.log.append, True)
        self.assertFalse((self.cache / deps._PACKAGES[2].filename).exists())
        self.assertIsNone(deps._runtime)
        self.assertNotIn("grpc", sys.modules)

    def test_malformed_metadata(self):
        self.fetch.side_effect = None
        for raw in (b"non-json", b'{"urls":[]}', b'{"urls":[{}]}'):
            self.fetch.return_value = raw
            with self.assertRaisesRegex(deps.SetupError, "PyPI"):
                deps.ensure(self.log.append, True)
        self.assertFalse(self.cache.exists())

    def test_reject_untrusted_redirects(self):
        handler = deps._Redirects(deps._CDN)
        for url in ("http://github.com/abc", "https://github.com.invalid/",
                    "https://user@github.com", "https://github.com:444/abc"):
            with self.subTest(url=url), self.assertRaises(deps.SetupError):
                handler.redirect_request(None, None, 302, "", {}, url)

    def test_unsafe_archive_members(self):
        folder = self.folder / "private"
        link = zipfile.ZipInfo("link")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for name in ("../escape", "/absolute", r"..\escape", "C:/outside", "x:y",
                     "NUL.txt", "bad./x", "dir//x", link):
            with self.subTest(name=name), self.assertRaises(deps.SetupError):
                deps._unpack(packed((name, b"x")), folder, False)
        self.assertFalse(folder.exists())
        self.assertFalse((self.folder / "escape").exists())
        with self.assertRaises(deps.SetupError):
            deps._unpack(packed(("old/" + deps._EXE, b"wrong path")), folder, True)
        with self.assertRaises(deps.SetupError):
            deps._unpack(packed(("file", b"x"), ("FILE", b"y")), folder, False)

    def test_preloaded_module_is_rejected(self):
        sys.modules["grpc"] = object()
        with self.assertRaises(deps.SetupError):
            deps.ensure(self.log.append, True)
        self.assertIsNone(deps._runtime)
        self.assertEqual(sys.path, self.orig_path)


if __name__ == "__main__":
    unittest.main()
