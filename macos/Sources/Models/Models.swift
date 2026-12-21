import Foundation

struct Options: Codable, Equatable {
    var download, share: String
    var sharing, auto, artwork, names, repair, expanded, hide: Bool
}

struct Edition: Decodable, Identifiable {
    let id: Int
    let title, author, narrator, source, route, detail: String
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
}
