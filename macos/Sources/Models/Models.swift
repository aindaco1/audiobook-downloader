import Foundation

struct Options: Codable, Equatable {
    var download, share: String
    var sharing, auto, artwork, names, repair, expanded, hide: Bool
    var concurrentDownloads: Int?
    static let limits = 1...8
    var limit: Int {
        get { min(Self.limits.upperBound, max(Self.limits.lowerBound, concurrentDownloads ?? 3)) }
        set { concurrentDownloads = newValue }
    }
}

struct Edition: Codable, Identifiable {
    let id: Int
    let title, author, narrator, source: String
    var route: String
    let detail: String
    let collection: Bool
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
    var id: String { name }
}

struct Batch: Decodable {
    struct Item: Decodable {
        let title, status: String
        let fraction: Double?
        var id, stage, path: String?
    }
    let updated: Double
    let running: Bool
    let items: [Item]
    var live: Bool { running && Date().timeIntervalSince1970 - updated < 45 }
}

struct Event: Decodable {
    var settings: Options?
    var enabled, shortlist: Bool?
    var books: [Edition]?
    var ticket: String?
    var hidden: Int?
    var more: Bool?
    var warnings, chapters: [String]?
    var network: [Endpoint]?
    var progress, message, detail, link, path, error, prompt: String?
    var fraction: Double?
    var peerIdle: Int?
}

struct Download: Codable, Identifiable {
    enum Stage: String, Codable {
        case queued, running, yielding, pausing, paused, removing, waiting, failed, completed
    }
    var id = UUID()
    let edition: Edition
    let ticket: String
    var force: Bool
    var stage: Stage = .queued
    var message = "Queued"
    var fraction: Double?
    var path: String?
    var warnings: [String]?
}
