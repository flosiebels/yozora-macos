"""Tests for checking Developer ID identities and passkey provisioning."""

from copy import deepcopy
import datetime
import hashlib
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import signing


DER = b"certificate A"
ID = hashlib.sha1(DER, usedforsecurity=False).hexdigest().upper()
TEAM = "TESTTEAM01"
APP = "com.siebels.yozora"


class SigningTest(unittest.TestCase):
    def setUp(self):
        self.profile = {
            "TeamIdentifier": [TEAM],
            "Platform": ["OSX"],
            "DeveloperCertificates": [DER],
            "ExpirationDate": datetime.datetime(2099, 1, 1),
            "ProvisionsAllDevices": True,
            "Entitlements": {
                "com.apple.application-identifier": TEAM + "." + APP,
                "keychain-access-groups": [TEAM + ".*"],
            },
        }

    def test_selects_application_identity_only(self):
        name = "Developer ID Application: Example Company (TESTTEAM01)"
        values = (f'  1) {"0" * 40} "Apple Development: Example"\n'
                  f'  2) {ID} "{name}"\n')
        for requested in ("", name, ID.lower()):
            self.assertEqual(signing.resolve_identity(values, requested), ID)
        duplicate = values + f'  3) {"1" * 40} "{name}"\n'
        for requested in ("", name, "0" * 40):
            with self.assertRaises(ValueError):
                signing.resolve_identity(duplicate, requested)
        self.assertEqual(signing.resolve_identity(duplicate, ID), ID)

    def test_accepts_exact_group_and_team_wildcard(self):
        signing.validate(self.profile, ID, TEAM, APP)
        self.profile["Entitlements"]["keychain-access-groups"] = [f"{TEAM}.{APP}.webauthn"]
        signing.validate(self.profile, ID, TEAM, APP)

    def test_rejects_replaced_certificate_on_same_team(self):
        self.profile["DeveloperCertificates"] = [b"certificate B"]
        with self.assertRaisesRegex(ValueError, "signing certificate"):
            signing.validate(self.profile, ID, TEAM, APP)

    def test_rejects_wrong_app_and_missing_passkey_entitlement(self):
        for key, value in [("com.apple.application-identifier", "TESTTEAM01.com.example.other"),
                           ("keychain-access-groups", ["TESTTEAM01.com.example.other.*"])]:
            p = deepcopy(self.profile)
            p["Entitlements"][key] = value
            with self.assertRaises(ValueError):
                signing.validate(p, ID, TEAM, APP)

    def test_rejects_expired_device_and_wrong_team_profiles(self):
        for key, value in [("ExpirationDate", datetime.datetime(2020, 1, 1)),
                           ("TeamIdentifier", ["OTHERTEAM1"]), ("Platform", ["iOS"]),
                           ("ProvisionsAllDevices", False)]:
            with self.assertRaises(ValueError):
                signing.validate({**self.profile, key: value}, ID, TEAM, APP)

    @patch.object(subprocess, "check_output")
    def test_explicit_mismatch_never_silently_disables_passkeys(self, get_profile):
        with tempfile.TemporaryDirectory() as root:
            file = Path(root) / "Yozora.provisionprofile"
            get_profile.return_value = plistlib.dumps(self.profile)
            self.assertEqual(signing.find_profile(ID, TEAM, APP, file), file.resolve())
            with self.assertRaisesRegex(ValueError, "Unusable profile"):
                signing.find_profile("1" * 40, TEAM, APP, file, optional=True)


if __name__ == "__main__":
    unittest.main()
