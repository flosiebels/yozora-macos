"""The Xcode release state machine must be resumable without a second upload."""

from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import xcode_notary as notary


class XcodeNotaryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.archive = self.root / "Yozora.xcarchive"
        self.options = self.root / "ExportOptions.plist"

    @patch.object(notary, "invoke")
    @patch.object(subprocess, "run")
    @patch.object(notary.time, "sleep")
    def test_resumes_xcode_processing_without_reuploading(self, delay, run, invoke):
        (self.root / "submitted").touch()
        run.side_effect = [
            subprocess.CompletedProcess(
                [], 70, "** EXPORT FAILED **",
                'error: Archive "Yozora.xcarchive" is processing and not ready for distribution.'),
            subprocess.CompletedProcess([], 0, "** EXPORT SUCCEEDED **", ""),
        ]
        self.assertEqual(notary.submit(self.archive, self.options),
                         self.root / "notarized/Yozora.app")
        invoke.assert_not_called()
        self.assertEqual(run.call_count, 2)
        delay.assert_called_once_with(30)

    @patch.object(notary, "invoke")
    @patch.object(subprocess, "run")
    @patch.object(notary.time, "sleep")
    def test_waits_for_processing_and_submits_once(self, delay, run, invoke):
        run.side_effect = [
            subprocess.CompletedProcess([], 70, "", "Notarization in progress"),
            subprocess.CompletedProcess([], 0, "OK", ""),
        ]
        output = notary.submit(self.archive, self.options)
        self.assertEqual(output, self.root / "notarized/Yozora.app")
        self.assertEqual(run.call_count, 2)
        delay.assert_called_once_with(30)
        self.assertEqual(invoke.call_args.args[1], "-exportArchive")
        self.assertEqual(run.call_args.args[0][1], "-exportNotarizedApp")
        output.mkdir(parents=True)
        self.assertEqual(output, notary.submit(self.archive, self.options))
        invoke.assert_called_once()
        self.assertEqual(run.call_count, 2)

    @patch.object(notary, "invoke")
    @patch.object(subprocess, "run")
    @patch.object(notary.time, "sleep")
    def test_rejection_stops_without_another_upload(self, delay, run, invoke):
        run.return_value = subprocess.CompletedProcess([], 70, "", "Rejected\n")
        with patch("sys.stderr"), self.assertRaisesRegex(ValueError, "export failed"):
            notary.submit(self.archive, self.options)
        self.assertTrue((self.root / "submitted").exists())
        run.return_value = subprocess.CompletedProcess([], 0, "OK", "")
        notary.submit(self.archive, self.options)
        invoke.assert_called_once()
        delay.assert_not_called()

    @patch.object(notary, "invoke", side_effect=subprocess.CalledProcessError(70, "xcodebuild"))
    def test_failed_upload_has_no_receipt(self, invoke):
        with self.assertRaises(subprocess.CalledProcessError):
            notary.submit(self.archive, self.options)
        self.assertFalse((self.root / "submitted").exists())


if __name__ == "__main__":
    unittest.main()
