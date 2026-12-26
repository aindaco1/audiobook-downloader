import SwiftUI

/// One compact readout for listings, completed downloads and inspected files.
struct BookFacts: View {
    let facts: [String: String]?
    let fallback: String
    var listing = false
    @State private var expanded = false

    private static let fields = ["Subtitle", "Author", "Narrator", "Language", "Edition", "Version", "Files", "Output",
                                 "Chapters", "Duration", "Audio", "Channels", "Sample rate", "Bit depth", "Bitrate mode",
                                 "Size", "Source size", "Joined size", "Torrent total", "Metadata", "Artwork", "Category", "Shelf rating",
                                 "Peer average", "Torrent created", "Publisher",
                                 "Published", "Released", "Library evidence", "Audiobookshelf", "Comments", "Availability", "Source repair", "Originals", "Warning"]
    var body: some View {
        if let facts, !facts.isEmpty {
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 10) {
                    summary(facts)
                        .monospacedDigit().fixedSize(horizontal: false, vertical: true)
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
                                    LabeledContent(key) {
                                        Text(value).multilineTextAlignment(.trailing)
                                            .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                                    }
                                }
                            }
                            if listing && facts["Edition"] == nil {
                                LabeledContent("Abridgment", value: "Unknown")
                            }
                            if facts["Joined size"] != nil {
                                Text("Estimated from track headers at 128 kb/s AAC. Artwork and encoding can change the final size.")
                                    .font(.caption).foregroundStyle(.secondary)
                            } else if facts["Duration"]?.hasPrefix("≈") == true {
                                Text("Duration estimated from file size and bitrate.")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                        }.font(.callout).padding(16).frame(width: 330)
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

    // Keep one wrapping line of text per edition. Measuring several alternative
    // stacks of labels for each incoming row is expensive during fast scrolling.
    static func summaryFields(_ facts: [String: String], listing: Bool) -> [(key: String, value: String)] {
        let keys = listing ? ["Language", "Edition", "Files", "Chapters", "Duration", "Audio"]
                           : ["Author", "Language", "Chapters", "Duration", "Audio"]
        var fields = keys.compactMap { key in facts[key].map { (key, $0) } }
        if let size = facts["Joined size"] { fields.append(("Size", size + " joined")) }
        else if let size = facts["Source size"] { fields.append(("Size", size + " source")) }
        else if let size = facts["Size"] { fields.append(("Size", size)) }
        return fields
    }

    private func summary(_ facts: [String: String]) -> Text {
        let fields = Self.summaryFields(facts, listing: listing)
        return fields.enumerated().reduce(Text("")) { line, item in
            let (key, value) = item.element
            let label: Text
            if key == "Language" {
                label = Text("\(Image(systemName: "globe")) \(value)").foregroundColor(.highlight)
            } else if key == "Chapters" {
                label = Text("\(Image(systemName: "list.number")) \(value)")
                    .foregroundColor(value == "0 chapters" ? .orange : .highlight)
            } else {
                label = Text(verbatim: value).foregroundColor(key == "Edition" && value != "Unabridged" ? .orange : .secondary)
            }
            return item.offset == 0 ? label : Text("\(line)   \(label)")
        }
    }
}
