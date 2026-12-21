import SwiftUI

/// One compact readout for listings, completed downloads and inspected files.
struct BookFacts: View {
    let facts: [String: String]?
    let fallback: String
    var listing = false
    @State private var expanded = false

    private static let fields = ["Author", "Narrator", "Language", "Edition", "Version", "Files", "Output",
                                 "Chapters", "Audio", "Channels", "Size", "Metadata", "Artwork", "Publisher",
                                 "Released", "Availability", "Warning"]
    private static let summary = ["Language", "Edition", "Files", "Chapters", "Audio", "Size"]
    var body: some View {
        if let facts, !facts.isEmpty {
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 10) {
                    ViewThatFits(in: .horizontal) {
                        strip(listing ? Self.summary : ["Author", "Language", "Chapters", "Audio"], facts)
                        strip(listing ? ["Language", "Files", "Chapters", "Size"] : ["Language", "Chapters", "Audio"], facts)
                        strip(["Chapters", "Audio"], facts)
                    }
                    Button { expanded.toggle() } label: {
                        Image(systemName: "info.circle").font(.body)
                    }
                    .buttonStyle(.plain).foregroundStyle(Color.highlight)
                    .accessibilityLabel(listing ? "Edition details" : "File details")
                    .help(listing ? "Show reported edition details" : "Show verified file details")
                    .popover(isPresented: $expanded, arrowEdge: .trailing) {
                        VStack(alignment: .leading, spacing: 10) {
                            Text(listing ? "Reported by provider" : "Verified file").font(.headline)
                            Divider()
                            ForEach(Self.fields, id: \.self) { key in
                                if let value = facts[key] {
                                    LabeledContent(key) { Text(value).multilineTextAlignment(.trailing).textSelection(.enabled) }
                                }
                            }
                            if listing && facts["Edition"] == nil {
                                LabeledContent("Abridgment", value: "Unknown")
                            }
                        }.font(.callout).padding(16).frame(width: 320)
                    }
                }
                if let warning = facts["Warning"] {
                    Label(warning, systemImage: "exclamationmark.triangle").foregroundStyle(.orange)
                }
            }.font(.callout)
        } else {
            Text(fallback).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }

    private func strip(_ keys: [String], _ data: [String: String]) -> some View {
        HStack(spacing: 12) {
            ForEach(keys, id: \.self) { key in
                if let value = data[key] {
                    if key == "Chapters" {
                        Label(value, systemImage: "list.number")
                            .foregroundStyle(value == "0 chapters" ? Color.orange : Color.highlight)
                    } else {
                        Text(value).foregroundStyle(key == "Edition" && value != "Unabridged" ? Color.orange : .secondary)
                    }
                }
            }
        }.monospacedDigit().fixedSize().accessibilityElement(children: .combine)
    }
}
