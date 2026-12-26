import Foundation

struct Options: Codable, Equatable {
    var download, share: String
    var sharing, auto, artwork, names, repair, expanded, hide: Bool
    var concurrentDownloads: Int?
    var retryOnNetworkChange: Bool?
    var stayConnected: Bool?
    var originals: String?
    var trashOriginals: Bool?
    var trimSilence: Bool?
    var wishlistAutoCheck: Bool?
    var wishlistIntervalHours: Int?
    var wishlistNextCheck: TimeInterval?
    var checksWishlist: Bool {
        get { wishlistAutoCheck == true }
        set { wishlistAutoCheck = newValue }
    }
    var checkHours: Int {
        get { wishlistIntervalHours.flatMap { $0 > 0 ? $0 : nil } ?? 12 }
        set { wishlistIntervalHours = newValue > 0 ? newValue : 12 }
    }
    var trimmingEnabled: Bool {
        get { trimSilence ?? true }
        set { trimSilence = newValue }
    }
    var cleanupEnabled: Bool {
        get { trashOriginals ?? true }
        set { trashOriginals = newValue }
    }
    var originalsFolder: String {
        get {
            if let originals, !originals.isEmpty { return originals }
            return URL(fileURLWithPath: download).deletingLastPathComponent().appendingPathComponent("M4B Originals").path
        }
        set { originals = newValue }
    }
    var separateOriginals: Bool {
        guard let originals, !originals.isEmpty else { return true }
        let base = URL(fileURLWithPath: originals).resolvingSymlinksInPath().pathComponents
        return [download, share].allSatisfy {
            let path = URL(fileURLWithPath: $0).resolvingSymlinksInPath().pathComponents
            return !path.starts(with: base) && !base.starts(with: path)
        }
    }
    var keepSoulseekOpen: Bool {
        get { stayConnected ?? false }
        set { stayConnected = newValue }
    }
    var networkRetry: Bool {
        get { retryOnNetworkChange ?? true }
        set { retryOnNetworkChange = newValue }
    }
    static let limits = 1...8
    var limit: Int {
        get { min(Self.limits.upperBound, max(Self.limits.lowerBound, concurrentDownloads ?? 3)) }
        set { concurrentDownloads = newValue }
    }
}

struct Wish: Decodable, Identifiable {
    let id, title, author: String
    let cached, owned: Bool
    var completedAt: TimeInterval?
}

struct Edition: Codable, Identifiable {
    let id: Int
    let title, author, narrator, source: String
    var route: String
    let detail: String
    let collection: Bool
    var facts: [String: String]?
    var completedBytes: Int?
    var singleM4B: Bool?
    var workID: String?
    var action: String {
        switch route {
        case "Saved": return "Inspect"
        case "Active": return "In progress"
        case "Join": return "Join…"
        case "Link": return "Copy link"
        case "Resume": return "Resume"
        default: return "Download"
        }
    }
}

struct Endpoint: Decodable, Identifiable {
    let name, state, detail: String
    let ms: Int
    var source: String?
    var id: String { name }
    var reachable: Bool { state == "Reachable" }
}

func transferLabel(_ provider: String) -> String {
    switch provider {
    case "AudioBook Bay": return "AudioBook Bay · BitTorrent"
    case "Soulseek": return "Soulseek · P2P"
    case "Golden Audiobooks", "I Am Going To Read", "Internet Archive": return provider + " · HTTPS"
    default: return provider
    }
}

struct Batch: Decodable {
    struct Item: Decodable {
        let title, status: String
        let fraction: Double?
        var id, stage, path: String?
        var provider: String?
        var sourceLabel: String {
            if let provider { return transferLabel(provider) }
            if stage != "completed", id?.count == 40 { return transferLabel("AudioBook Bay") }
            return "Earlier download · source unknown"
        }
    }
    let updated: Double
    let running: Bool
    let items: [Item]
    var live: Bool { running && Date().timeIntervalSince1970 - updated < 45 }
}

struct SoulseekAccount: Decodable {
    let username, scope, session, note: String
    let enabled, sharing: Bool
    let eligible: Int
}

struct AuditRow: Decodable, Identifiable {
    let id, title: String
    let issues: [String]
    let review, repairable: Bool
    let server, syncToken: String?
}

struct Event: Decodable {
    var audit: [AuditRow]?
    var auditSummary: String?
    var shelfConnected: Bool?
    var shelfAutomatic: Bool?
    var shelfSummary: String?
    var refreshed: [Event]?
    var account: SoulseekAccount?
    var settings: Options?
    var enabled: Bool?
    var wishes: [Wish]?
    var completedWishes: [Wish]?
    var addedWishIDs: [String]?
    var removedWishIDs: [String]?
    var verifiedBytes: Int64?
    var pendingRepairSHA256: String?
    var recommendedID: Int?
    var books: [Edition]?
    var ticket: String?
    var hidden: Int?
    var warnings, chapters: [String]?
    var network: [Endpoint]?
    var unavailable: [String: String]?
    var progress, message, detail, link, path, error, prompt: String?
    var previousPath: String?
    var fraction: Double?
    var peerIdle: Int?
    var facts: [String: String]?
    var provider: String?
    var networkStall: Bool?
    var retained: Bool?
}

struct Download: Codable, Identifiable {
    enum Recovery: String, Codable { case verify, repair }
    var recovery: Recovery?
    enum Stage: String, Codable {
        case queued, running, yielding, pausing, paused, removing, waiting, failed, completed
    }
    var id = UUID()
    let edition: Edition
    let ticket: String
    var force: Bool
    var wishID: String?
    var verifiedBytes: Int64?
    var pendingRepairSHA256: String?
    var stage: Stage = .queued
    var retryAt: Date?
    var ready: Bool { stage == .queued && retryAt == nil }
    var message = "Queued"
    var fraction: Double?
    var path: String?
    var warnings: [String]?
    var facts: [String: String]?
    var provider: String?
    var completedTitle: String { facts?["Title"] ?? edition.title }
    var sourceLabel: String { transferLabel(provider ?? edition.source) }
    var networkStall: Bool?
}

/// Legacy queue reports store the retry and provider check in the same line.
struct TransferStatus {
    let headline: String
    let retry: String?
    let details: [String]
    let waiting: Bool

    init(_ message: String, fraction: Double?, failed: Bool) {
        var parts = message.components(separatedBy: " · ")
        if failed {
            headline = message
            retry = nil
            details = []
            waiting = false
            return
        }
        if fraction != nil, let i = parts.firstIndex(where: { $0.range(of: #"^\d+(\.\d+)?%$"#, options: .regularExpression) != nil }) {
            parts.remove(at: i)
        }
        if let i = parts.firstIndex(where: { $0.lowercased().hasPrefix("retry in ") }) {
            retry = String(parts.remove(at: i).dropFirst("retry in ".count))
        } else { retry = nil }
        let extra = parts.firstIndex { $0.hasPrefix("No alternate ") || $0.hasPrefix("unavailable ") } ?? parts.endIndex
        details = parts[extra...].map { value in
            if value.hasPrefix("No alternate ") { return "No alternative found at " + value.dropFirst("No alternate ".count) }
            if value.hasPrefix("unavailable ") { return "Unavailable providers\n" + value.dropFirst("unavailable ".count) }
            return value
        }
        headline = extra == 0 ? "Downloading" : parts[..<extra].joined(separator: " · ")
        waiting = retry != nil || headline.localizedCaseInsensitiveContains("waiting for peer")
            || headline.localizedCaseInsensitiveContains("no connected peers")
    }
}
