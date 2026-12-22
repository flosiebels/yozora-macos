#!/usr/bin/env python3
"""Build a Sparkle item for a notarized ZIP signed separately from packaging."""

import argparse
import base64
from email.utils import formatdate
from pathlib import Path
import plistlib
import re
import xml.etree.ElementTree as ET
import zipfile


SPARKLE = "http://www.andymatuschak.org/xml-namespaces/sparkle"
ET.register_namespace("sparkle", SPARKLE)


def appcast(archive, signature, version, prefix):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) or archive.name != f"Yozora-{version}-arm64.zip":
        raise ValueError("Expected the arm64 ZIP for the selected release.")
    if len(base64.b64decode(signature, validate=True)) != 64:
        raise ValueError("Expected a base64 Ed25519 archive signature.")
    with zipfile.ZipFile(archive) as source:
        info = plistlib.loads(source.read("Yozora.app/Contents/Info.plist"))
    if info["CFBundleVersion"] != version or info["CFBundleShortVersionString"] != version:
        raise ValueError("Version in the signed app does not match the release.")
    if info.get("SURequireSignedFeed"):
        raise ValueError("Use generate_appcast for signed XML feeds.")

    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = "Yozora"
    item = ET.SubElement(channel, "item")
    ET.SubElement(item, "title").text = version
    ET.SubElement(item, "pubDate").text = formatdate(usegmt=True)
    for name, value in (("version", version), ("shortVersionString", version),
                        ("minimumSystemVersion", info["LSMinimumSystemVersion"]),
                        ("hardwareRequirements", "arm64")):
        ET.SubElement(item, f"{{{SPARKLE}}}{name}").text = value
    enclosure = ET.SubElement(item, "enclosure", url=prefix + archive.name,
                              length=str(archive.stat().st_size), type="application/octet-stream")
    enclosure.set(f"{{{SPARKLE}}}edSignature", signature)
    ET.indent(rss, space="    ")
    return ET.ElementTree(rss)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("signature", type=Path)
    parser.add_argument("version")
    parser.add_argument("prefix")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    # release.sh verifies the signature over the exact ZIP before publishing.
    feed = appcast(args.archive, args.signature.read_text().strip(), args.version, args.prefix)
    feed.write(args.output, encoding="utf-8", xml_declaration=True)


if __name__ == "__main__":
    main()
