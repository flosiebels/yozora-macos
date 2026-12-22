// Copyright 2026 The Yozora Authors
// SPDX-License-Identifier: GPL-3.0-only

import CryptoKit
import Foundation

func require(_ value: Bool, _ message: String) {
    if !value {
        FileHandle.standardError.write(Data((message + "\n").utf8))
        exit(1)
    }
}

func check() throws {
    let args = CommandLine.arguments
    require(args.count >= 6, "Usage: verify-feed.swift key.pub appcast.xml version URL-prefix archive.zip ...")
    let key = try String(contentsOfFile: args[1], encoding: .utf8)
        .trimmingCharacters(in: .whitespacesAndNewlines)
    let doc = try XMLDocument(contentsOf: URL(fileURLWithPath: args[2]),
                              options: [.nodeLoadExternalEntitiesNever])
    let version = args[3]
    let prefix = args[4]
    let namespace = "http://www.andymatuschak.org/xml-namespaces/sparkle"
    guard let bytes = Data(base64Encoded: key), let root = doc.rootElement(),
          root.name == "rss", root.resolveNamespace(forName: "sparkle:version")?.stringValue == namespace,
          root.elements(forName: "channel").count == 1,
          let channel = root.elements(forName: "channel").first else {
        require(false, "Invalid update key or appcast format")
        return
    }
    let publicKey = try Curve25519.Signing.PublicKey(rawRepresentation: bytes)
    let items = channel.elements(forName: "item")
    var remaining = Set(args.dropFirst(5))
    require(items.count == remaining.count, "Expected one appcast item per archive")
    for item in items {
        func field(_ name: String) -> String? {
            let fields = item.elements(forName: "sparkle:" + name)
            return fields.count == 1 ? fields[0].stringValue : nil
        }
        let enclosures = item.elements(forName: "enclosure")
        require(enclosures.count == 1 && field("version") == version &&
                field("shortVersionString") == version, "Unexpected update version or enclosures")
        let enclosure = enclosures[0]
        func attr(_ name: String) -> String? { enclosure.attribute(forName: name)?.stringValue }
        guard let file = remaining.first(where: { prefix + URL(fileURLWithPath: $0).lastPathComponent == attr("url") }),
              let signature = Data(base64Encoded: attr("sparkle:edSignature") ?? "") else {
            require(false, "Missing archive, signature or incorrect download URL")
            return
        }
        let url = URL(fileURLWithPath: file)
        if url.lastPathComponent.hasSuffix("-arm64.zip") {
            require(field("hardwareRequirements") == "arm64" && field("minimumSystemVersion")?.isEmpty == false,
                    "Unexpected platform requirements for the arm64 update")
        }
        let data = try Data(contentsOf: url, options: .mappedIfSafe)
        require(attr("length") == String(data.count) && data.count > 0, "Incorrect archive size")
        require(publicKey.isValidSignature(signature, for: data), "Invalid Sparkle update signature")
        remaining.remove(file)
        print("Verified \(url.lastPathComponent) against the pinned Sparkle key and update URL.")
    }
    require(remaining.isEmpty, "An archive is missing from the appcast")
}

do {
    try check()
} catch {
    require(false, "Could not verify the appcast. \(error)")
}
