import SwiftUI
import AppKit

@MainActor final class Store: ObservableObject {
    enum Tab { case search, downloads, network }
    @Published var tab: Tab = .search
    @Published var options: Options?
    @Published var enabled = false
    @Published var shortlist = false
    @Published var query = ""
    @Published var field = "title"
    @Published var expanded = false
    @Published var page = 1
    @Published var results: Event?
    @Published var endpoints = [Endpoint]()
    @Published var checked: Date?
    @Published var batch: Batch?
    @Published var info: Event?
    @Published var failure: String?

    struct Confirmation {
        let edition: Edition
        let ticket: String
        let message: String
        var job: UUID?
    }
    @Published var confirm: Confirmation?

    enum Operation: CaseIterable { case transfer, foreground }
    struct Activity {
        let title: String
        var message: String
        var fraction: Double?
        var stopping = false
    }
    @Published private(set) var activities = [Operation: Activity]()
    private var processes = [Operation: Process]()
    var busy: Bool { !activities.isEmpty }
    var foregroundBusy: Bool { activities[.foreground] != nil }
    var transferring: Bool { activities[.transfer] != nil }
    typealias Start = ([String: Any], @escaping @MainActor (Event) -> Void) throws -> Process
    private let start: Start

    @Published var downloads = [Download]()
    @Published var batchActions = [String: String]()
    let directory: URL?
    var current: UUID?
    var quitting = false

    init(directory: URL? = nil, start: @escaping Start = Engine.start) {
        self.directory = directory
        self.start = start
        restore()
    }

    var folder: URL? { options.map { URL(fileURLWithPath: $0.download, isDirectory: true) } }

    func save(_ new: Options) {
        do {
            try FileManager.default.createDirectory(at: Engine.home, withIntermediateDirectories: true,
                                                     attributes: [.posixPermissions: 0o700])
            try JSONEncoder().encode(new).write(to: Engine.home.appendingPathComponent("settings.json"), options: .atomic)
            if new.expanded != options?.expanded { expanded = new.expanded }
            if new.download != options?.download { results = nil }
            options = new
        } catch { failure = error.localizedDescription }
    }

    func run(_ action: String, _ label: String, _ args: [String: Any] = [:], edition: Edition? = nil,
             ticket: String? = nil) {
        let job = (args["job"] as? String).flatMap(UUID.init(uuidString:))
        let op: Operation = job != nil || action == "probe" ? .transfer : .foreground
        guard activities[op] == nil else { return }
        var payload = args
        payload["action"] = action
        let selection = ticket ?? results?.ticket
        if let edition { payload["id"] = edition.id; payload["ticket"] = selection }
        activities[op] = Activity(title: edition?.title ?? label, message: label)
        failure = nil
        if action == "find" || action == "saved" { info = nil }
        do {
            processes[op] = try start(payload) { [weak self] event in
                guard let self, let task = self.activities[op] else { return }
                if let text = event.progress {
                    guard !task.stopping else { return }
                    if let job, let i = self.downloads.firstIndex(where: { $0.id == job }) {
                        self.downloads[i].message = text
                        self.downloads[i].fraction = event.fraction
                    }
                    self.activities[op] = Activity(title: task.title, message: text, fraction: event.fraction)
                    return
                }
                self.processes[op] = nil
                self.activities[op] = nil
                defer { if op == .transfer { self.pump() } }
                if let job {
                    self.finish(job, event)
                    return
                }
                if task.stopping { return }
                if let error = event.error {
                    self.failure = op == .transfer ? "\(task.title) · \(error)" : error
                    return
                }
                if let options = event.settings { self.options = options; self.expanded = options.expanded }
                if let saved = event.shortlist { self.shortlist = saved }
                if let enabled = event.enabled { self.enabled = enabled }
                if let list = event.network { self.endpoints = list; self.checked = Date() }
                if event.books != nil {
                    self.results = event
                    self.page = args["page"] as? Int ?? 1
                }
                if let prompt = event.prompt, let edition, let selection {
                    self.confirm = Confirmation(edition: edition, ticket: selection, message: prompt)
                }
                if let link = event.link {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(link, forType: .string)
                }
                if event.message != nil { self.info = event }
            }
        } catch {
            activities[op] = nil
            if let job {
                finish(job, Event(error: error.localizedDescription))
                pump()
            } else { failure = error.localizedDescription }
        }
    }

    func stop(_ op: Operation) {
        guard let process = processes[op] else { return }
        activities[op]?.stopping = true
        activities[op]?.message = "Stopping…"
        guard process.isRunning else { return }
        process.interrupt()
        Task {
            try? await Task.sleep(for: .seconds(5))
            if process.isRunning { process.terminate() }
        }
    }

    func stopAll() {
        quitting = true
        Operation.allCases.forEach(stop)
    }

    func search(_ next: Int = 1) {
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !term.isEmpty else { return }
        run("find", "Searching…", ["query":term, "page":next, "field":field, "expanded":expanded])
    }

    func accept(_ request: Confirmation) {
        if let job = request.job { resume(job) }
        else { enqueue(request.edition, ticket: request.ticket, force: true) }
    }

    func choose(_ book: Edition) {
        switch book.route {
        case "Join":
            if let ticket = results?.ticket {
                confirm = Confirmation(edition: book, ticket: ticket,
                    message: book.detail + "\n\nJoining re-encodes the audio once. Original tracks are kept in M4B Originals.")
            }
        case "Link": run("copy", "Getting link…", edition: book)
        case "Active": tab = .downloads
        case "Saved": run("get", "Inspecting…", edition: book)
        default:
            if let ticket = results?.ticket { enqueue(book, ticket: ticket) }
        }
    }

    func checkNetwork() { run("network", "Checking providers…") }

    func file(_ action: String) {
        let panel = NSOpenPanel()
        panel.directoryURL = folder
        panel.message = action == "repair" ? "Repair an M4B and keep its original" : "Inspect an M4B"
        guard panel.runModal() == .OK, let path = panel.url?.path else { return }
        run(action, "Reading the audiobook…", ["path":path])
    }

    func openLibrary() {
        guard let folder else { return }
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            NSWorkspace.shared.open(folder)
        } catch { failure = error.localizedDescription }
    }

    func refreshBatch() async {
        guard let url = directory?.appendingPathComponent("queue.json") else { return }
        batch = await Task.detached(priority: .utility) { () -> Batch? in
            guard (try? url.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink) == false else { return nil }
            return try? JSONDecoder().decode(Batch.self, from: Data(contentsOf: url))
        }.value
    }
}
