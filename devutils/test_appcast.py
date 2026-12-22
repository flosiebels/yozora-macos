"""Test the detached signature path without any signing credentials."""

import base64
from pathlib import Path
import plistlib
import tempfile
import unittest
import zipfile

from appcast import appcast, SPARKLE


class AppcastTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.archive = Path(temp.name) / "Yozora-1.0.0-arm64.zip"
        self.signature = base64.b64encode(bytes(64)).decode()
        self.prefix = "https://example.org/downloads/v1.0.0/"
        self.bundle()

    def bundle(self, **overrides):
        info = dict(CFBundleVersion="1.0.0", CFBundleShortVersionString="1.0.0",
                    LSMinimumSystemVersion="13.0")
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("Yozora.app/Contents/Info.plist", plistlib.dumps(info | overrides))

    def feed(self):
        return appcast(self.archive, self.signature, "1.0.0", self.prefix)

    def test_metadata(self):
        item = self.feed().find("channel/item")
        self.assertEqual(item.findtext(f"{{{SPARKLE}}}version"), "1.0.0")
        self.assertEqual(item.findtext(f"{{{SPARKLE}}}minimumSystemVersion"), "13.0")
        self.assertEqual(item.findtext(f"{{{SPARKLE}}}hardwareRequirements"), "arm64")
        enclosure = item.find("enclosure")
        self.assertEqual(enclosure.get("length"), str(self.archive.stat().st_size))
        self.assertEqual(enclosure.get("url"), self.prefix + self.archive.name)
        self.assertEqual(enclosure.get(f"{{{SPARKLE}}}edSignature"), self.signature)

    def test_requires_matching_release(self):
        self.bundle(CFBundleShortVersionString="1.1.0")
        with self.assertRaisesRegex(ValueError, "Version"):
            self.feed()
        self.archive = self.archive.with_name("Yozora-1.0.0-x86_64.zip")
        with self.assertRaisesRegex(ValueError, "arm64"):
            self.feed()

    def test_requires_archive_signature(self):
        for signature in ("", "?", base64.b64encode(bytes(32)).decode()):
            self.signature = signature
            with self.assertRaises(ValueError):
                self.feed()

    def test_refuses_apps_requiring_signed_xml(self):
        self.bundle(SURequireSignedFeed=True)
        with self.assertRaisesRegex(ValueError, "signed XML"):
            self.feed()


if __name__ == "__main__":
    unittest.main()
