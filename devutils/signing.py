#!/usr/bin/env python3
"""Find the Developer ID certificate and validate the Mac passkey profile."""

import argparse
import datetime
import hashlib
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def resolve_identity(listing, requested):
    identities = re.findall(r'^\s*\d+\)\s+([0-9A-F]{40}) "(Developer ID Application: .*)"$',
                            listing, re.MULTILINE)
    matches = {digest for digest, name in identities
               if not requested or requested.upper() == digest or requested == name}
    if len(matches) != 1:
        raise ValueError("Expected one Developer ID Application identity. "
                         "Set YOZORA_SIGN_IDENTITY to its full name or hash.")
    return matches.pop()


def validate(profile, identity, team, bundle):
    # security find-identity identifies a certificate by its SHA-1 fingerprint.
    # A replacement certificate can have exactly the same common name and team.
    if not any(hashlib.sha1(der, usedforsecurity=False).hexdigest().upper() == identity
               for der in profile.get("DeveloperCertificates", ())):
        raise ValueError("The profile does not include the selected signing certificate.")
    if team not in profile.get("TeamIdentifier", ()) or "OSX" not in profile.get("Platform", ()):
        raise ValueError("The profile is for a different team or platform.")
    if profile.get("ProvisionsAllDevices") is not True:
        raise ValueError("A Developer ID distribution profile is required.")
    expiry = profile.get("ExpirationDate")
    if not expiry or expiry.replace(tzinfo=datetime.timezone.utc) <= datetime.datetime.now(
            datetime.timezone.utc):
        raise ValueError("The profile is expired or has no expiration.")
    allowed = profile.get("Entitlements", {})
    name = f"{team}.{bundle}"
    if allowed.get("com.apple.application-identifier") not in {name, f"{team}.*"}:
        raise ValueError("The profile belongs to a different application.")
    groups = allowed.get("keychain-access-groups", ())
    if not {f"{team}.*", f"{name}.webauthn"}.intersection(groups):
        raise ValueError("The profile does not allow Yozora's passkey group.")


def find_profile(identity, team, bundle, selected=None, optional=False):
    default = ROOT / "scripts/Yozora.provisionprofile"
    if not selected and default.is_file():
        selected = default
    if selected:
        choices = [Path(selected).expanduser().resolve()]
    else:
        library = Path.home() / "Library"
        choices = sorted(path for folder in ("Developer/Xcode/UserData", "MobileDevice")
                         for path in (library / folder / "Provisioning Profiles").glob(
                             "*.provisionprofile"))
    found = []
    for path in choices:
        try:
            if not selected and bundle.encode() not in path.read_bytes():
                continue
            data = subprocess.check_output(["security", "cms", "-D", "-i", path],
                                           stderr=subprocess.DEVNULL)
            profile = plistlib.loads(data)
            validate(profile, identity, team, bundle)
            found.append((profile["ExpirationDate"], path))
        except (ValueError, KeyError, TypeError, plistlib.InvalidFileException, OSError,
                subprocess.CalledProcessError) as error:
            if selected:
                raise ValueError(f"Unusable profile {path}. {error}") from error
    if found:
        return max(found)[1]
    if optional:
        return ""
    raise ValueError("No current Developer ID profile includes this signing certificate and "
                     "Yozora's passkey group. Set YOZORA_PROVISIONING_PROFILE to a matching profile.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--optional", action="store_true", help="allow local tests without passkeys")
    args = parser.parse_args()
    listing = subprocess.check_output(["security", "find-identity", "-v", "-p", "codesigning"],
                                      text=True)
    identity = resolve_identity(listing, os.environ.get("YOZORA_SIGN_IDENTITY", ""))
    branding = ROOT / "build/src/chrome/app/theme/chromium/BRANDING"
    tags = dict(line.split("=", 1) for line in branding.read_text().splitlines()
                if line.startswith(("MAC_TEAM_ID=", "MAC_BUNDLE_ID=")))
    profile = find_profile(identity, tags["MAC_TEAM_ID"], tags["MAC_BUNDLE_ID"],
                           os.getenv("YOZORA_PROVISIONING_PROFILE"), args.optional)
    print(identity)
    print(profile)


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
