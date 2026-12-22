#!/usr/bin/env python3
"""Notarize a Developer ID app with the team signed into Xcode."""

import argparse
import datetime
import hashlib
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile
import time

from signing import ROOT, validate


def capture(*args):
    return subprocess.check_output(args, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE)


def invoke(*args):
    subprocess.run(args, stdin=subprocess.DEVNULL, check=True)


def info(app):
    return plistlib.loads((app / "Contents/Info.plist").read_bytes())


def versions(core):
    return ((core / "yozora/version.txt").read_text().strip(),
            (core / "ungoogled-chromium/chromium_version.txt").read_text().strip())


def signing_details(app):
    details = subprocess.run(["codesign", "-dvvv", app], check=True, capture_output=True,
                             text=True).stderr
    def field(name):
        match = re.search(rf"^{name}=(.+)$", details, re.MULTILINE)
        if not match:
            raise ValueError(f"{app.name} lacks a signed {name} field.")
        return match.group(1)
    if not field("Authority").startswith("Developer ID Application: ") or not field("Timestamp"):
        raise ValueError("Expected a timestamped Developer ID Application signature.")
    return field("TeamIdentifier"), field("Authority"), field("CDHash")


def check_bundle(app, version, chromium, *, notarized):
    if app.name != "Yozora.app" or not app.is_dir() or app.is_symlink():
        raise ValueError("Expected a Yozora.app bundle.")
    invoke("codesign", "--verify", "--deep", "--strict", app)
    props = info(app)
    bundle = "com.siebels.yozora"
    team, identity, code_hash = signing_details(app)
    repo = os.environ.get("YOZORA_REPO", "flosiebels/yozora")
    branding = ROOT / "build/src/chrome/app/theme/chromium/BRANDING"
    if branding.is_file() and "MAC_TEAM_ID=" + team not in branding.read_text().splitlines():
        raise ValueError("Unexpected signing team for Yozora.")
    expected = {
        "CFBundleIdentifier": bundle,
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version,
        "ChromiumVersion": chromium,
        "SUPublicEDKey": (ROOT / "scripts/update-key.pub").read_text().strip(),
        "SUFeedURL": f"https://github.com/{repo}/releases/latest/download/appcast.xml",
        "SUEnableAutomaticChecks": True,
        "SUAutomaticallyUpdate": True,
    }
    for key, value in expected.items():
        if props.get(key) != value:
            raise ValueError(f"Unexpected {key} in the signed app.")
    if not (app / "Contents/Frameworks/Sparkle.framework/Sparkle").is_file():
        raise ValueError("Missing Sparkle framework.")
    profile = plistlib.loads(capture("security", "cms", "-D", "-i",
                                    app / "Contents/embedded.provisionprofile"))
    with tempfile.TemporaryDirectory() as work:
        prefix = Path(work) / "signer"
        capture("codesign", "-d", "--extract-certificates=" + str(prefix), app)
        leaf = Path(str(prefix) + "0").read_bytes()
        validate(profile, hashlib.sha1(leaf, usedforsecurity=False).hexdigest().upper(), team, bundle)
    rights = plistlib.loads(capture("codesign", "-d", "--entitlements", "-", "--xml", app))
    if (rights.get("com.apple.application-identifier") != f"{team}.{bundle}" or
            f"{team}.{bundle}.webauthn" not in rights.get("keychain-access-groups", ()) or
            rights.get("com.apple.security.get-task-allow")):
        raise ValueError("Unexpected signing entitlements. Check passkeys and hardened release signing.")
    if notarized:
        invoke("xcrun", "stapler", "validate", app)
        invoke("spctl", "--assess", "--type", "execute", "--verbose=2", app)
    return team, identity, code_hash


def prepare(app, folder, team, identity):
    # Xcode's archive export signs and submits for Developer ID distribution.
    # Preserve the input bundle so an unsuccessful submission can be resumed.
    archive = folder / "Yozora.xcarchive"
    if not archive.exists():
        props = info(app)
        saved = {name: props[name] for name in
                 ("CFBundleIdentifier", "CFBundleVersion", "CFBundleShortVersionString")}
        saved.update(ApplicationPath="Applications/Yozora.app", Team=team,
                     SigningIdentity=identity,
                     Architectures=capture("lipo", "-archs", app / "Contents/MacOS/Yozora")
                     .decode().split())
        archive_info = dict(ApplicationProperties=saved, ArchiveVersion=2,
                            CreationDate=datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None),
                            Name="Yozora", SchemeName="Yozora")
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            path = Path(temp) / archive.name
            dest = path / "Products/Applications/Yozora.app"
            dest.parent.mkdir(parents=True)
            invoke("ditto", app, dest)
            (path / "Info.plist").write_bytes(plistlib.dumps(archive_info))
            path.rename(archive)
    options = folder / "ExportOptions.plist"
    options.write_bytes(plistlib.dumps(dict(method="developer-id", signingStyle="automatic",
                                           teamID=team, destination="upload",
                                           stripSwiftSymbols=False)))
    return archive, options


def submit(archive, options):
    folder = archive.parent
    sent = folder / "submitted"
    if not sent.exists():
        invoke("xcodebuild", "-exportArchive", "-archivePath", archive,
               "-exportOptionsPlist", options, "-exportPath", folder / "submission")
        sent.touch()
    output = folder / "notarized"
    if (output / "Yozora.app").is_dir():
        return output / "Yozora.app"
    # Xcode exports only after the submission is accepted. Retry pending
    # responses, never a rejection or an authentication failure.
    for attempt in range(60):
        proc = subprocess.run(["xcodebuild", "-exportNotarizedApp", "-archivePath", archive,
                               "-exportPath", output], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True)
        if proc.returncode == 0:
            return output / "Yozora.app"
        message = proc.stderr + proc.stdout
        if not any(term in message.lower() for term in
                   ("in progress", "still processing", "not yet", "currently processing",
                    "has not completed", "hasn't finished", "pending",
                    "is processing and not ready for distribution")):
            sys.stderr.write(message)
            raise ValueError("Notarized export failed. The submitted archive is preserved.")
        print(f"Waiting for Apple to finish processing ({attempt + 1}/60).", flush=True)
        time.sleep(30)
    raise ValueError("Processing is still pending. Resume this command with the same app.")


def verify_zip(archive, version, chromium):
    with tempfile.TemporaryDirectory(dir=archive.parent) as temp:
        invoke("ditto", "-x", "-k", archive, temp)
        return check_bundle(Path(temp) / "Yozora.app", version, chromium, notarized=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--submit", action="store_true", help="send a signed app to Apple's notary service")
    mode.add_argument("--verify", action="store_true", help="verify a notarized ZIP or application")
    args = parser.parse_args()
    core = Path(os.environ.get("YOZORA_CORE", ROOT / "yozora"))
    version, chromium = versions(core)
    app = args.path.resolve()
    if args.verify:
        if app.suffix == ".zip":
            verify_zip(app, version, chromium)
        else:
            check_bundle(app, version, chromium, notarized=True)
        return
    revision = capture("git", "-C", core, "rev-parse", "--verify", "HEAD").decode().strip()
    if capture("git", "-C", core, "status", "--porcelain", "--untracked-files=normal"):
        raise ValueError("Commit the browser source before submitting it for distribution.")
    team, identity, code_hash = check_bundle(app, version, chromium, notarized=False)
    branding = (ROOT / "build/src/chrome/app/theme/chromium/BRANDING").read_text().splitlines()
    if "MAC_TEAM_ID=" + team not in branding:
        raise ValueError("Signed team differs from the Chromium build.")
    arch = "-".join(capture("lipo", "-archs", app / "Contents/MacOS/Yozora").decode().split())
    name = f"Yozora-{version}-{arch}"
    folder = ROOT / "build/notary" / f"{name}-{code_hash}"
    folder.mkdir(parents=True, exist_ok=True)
    archive, options = prepare(app, folder, team, identity)
    if signing_details(archive / "Products/Applications/Yozora.app") != (team, identity, code_hash):
        raise ValueError("Cached archive does not match the signed input.")
    approved = submit(archive, options)
    invoke("xcrun", "stapler", "staple", approved)
    signed = check_bundle(approved, version, chromium, notarized=True)
    if signed[0] != team:
        raise ValueError("Xcode signed for a different team.")
    output = ROOT / "build" / f"{name}.zip"
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        staged = Path(temp) / output.name
        invoke("ditto", "-c", "-k", "--keepParent", approved, staged)
        if verify_zip(staged, version, chromium) != signed:
            raise ValueError("ZIP differs from the notarized app.")
        staged.replace(output)
    with output.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    Path(str(output) + ".receipt").write_text(f"{revision} {digest}\n")
    print(f"Notarized app  {approved}")
    print(f"Verified ZIP   {output}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
