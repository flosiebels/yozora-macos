"""Checks for importing an isolated remote source tree, with no SSH or browser."""

import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import remote_prepare as remote


class RemoteSourceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.core = self.root / "browser"
        self.src = self.root / "src"
        (self.core / "ungoogled-chromium").mkdir(parents=True)
        (self.core / "ungoogled-chromium/chromium_version.txt").write_text("159.0.8154.112\n")
        (self.core / "chromium").mkdir()
        (self.src / "chrome").mkdir(parents=True)
        (self.src / ".gn").touch()
        (self.src / ".yozora-finalized").touch()
        (self.src / "chrome/VERSION").write_text("MAJOR=159\nMINOR=0\nBUILD=8154\nPATCH=112\n")
        (self.core / "chromium/example.cc").write_bytes(b"source")
        (self.src / "example.cc").write_bytes(b"source")
        (self.src / ".yozora-sources.json").write_text(json.dumps({
            "example.cc": hashlib.sha256(b"source").hexdigest()
        }))

    def test_source_transfer_includes_dotfiles_and_internal_links(self):
        (self.src / "version").symlink_to("chrome/VERSION")
        archive = self.root / "source.tar.gz"
        subprocess.run(["tar", "-czf", archive, "-C", self.src, "."], check=True)
        dest = self.root / "dest"
        dest.mkdir()
        remote.unpack(archive, dest)
        remote.verify(dest, self.core)
        self.assertEqual((dest / "version").resolve(), dest / "chrome/VERSION")

    def test_source_transfer_rejects_external_links(self):
        (self.src / "browser").symlink_to("../browser")
        archive = self.root / "source.tar.gz"
        subprocess.run(["tar", "-czf", archive, "-C", self.src, "."], check=True)
        dest = self.root / "dest"
        dest.mkdir()
        with self.assertRaisesRegex(ValueError, "symlink leaves"):
            remote.unpack(archive, dest)

    def test_only_hosts_and_ssh_aliases(self):
        for host in ("build-node", "builder@build-host.example.org", "192.0.2.14"):
            self.assertEqual(remote.check_host(host), host)
        for host in ("", "-oProxyCommand=x", "build-node; true", "a:x", "a b", "a@-o"):
            with self.assertRaises(ValueError):
                remote.check_host(host)

    @patch("remote_prepare.subprocess.run")
    def test_rejects_an_existing_tree_before_connecting(self, run):
        for path in (self.src, self.root / "link"):
            if path != self.src:
                path.symlink_to(self.root / "missing")
            with self.assertRaises(ValueError):
                remote.run("build-node", "arm64", self.core, path)
        run.assert_not_called()

    def test_checks_version_and_source_contents(self):
        remote.verify(self.src, self.core)
        (self.src / "example.cc").write_text("changed")
        with self.assertRaisesRegex(ValueError, "Invalid source"):
            remote.verify(self.src, self.core)
        (self.src / "chrome/VERSION").write_text("MAJOR=158\nMINOR=0\nBUILD=0\nPATCH=0\n")
        with self.assertRaisesRegex(ValueError, "Chromium 158"):
            remote.verify(self.src, self.core)

    def test_rejects_cache_containing_compiler_output(self):
        (self.src / "out").mkdir()
        with self.assertRaisesRegex(ValueError, "already built"):
            remote.verify(self.src, self.core)

    def test_manifest_cannot_select_an_unrelated_file(self):
        (self.src / ".yozora-sources.json").write_text('{"../unrelated":"abc"}')
        with self.assertRaisesRegex(ValueError, "different revision"):
            remote.verify(self.src, self.core)

    def test_target_must_be_a_regular_path(self):
        path = self.src / "example.cc"
        path.unlink()
        path.symlink_to(self.core / "chromium/example.cc")
        with self.assertRaisesRegex(ValueError, "Invalid source"):
            remote.verify(self.src, self.core)


if __name__ == "__main__":
    unittest.main()
