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
    @Published var progress: String?
    @Published var fraction: Double?
    @Published var confirm: Edition?
    @Published var warning = ""
    @Published var failure: String?
    private var process: Process?
    private var stopped = false
    var busy: Bool { progress != nil }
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

    func run(_ action: String, _ label: String, _ args: [String: Any] = [:], edition: Edition? = nil) {
        guard !busy else { return }
        var payload = args
        payload["action"] = action
        if let edition { payload["id"] = edition.id; payload["ticket"] = results?.ticket }
        stopped = false
        progress = label
        failure = nil
        do {
            process = try Engine.start(payload) { [weak self] event in
                guard let self else { return }
                if let text = event.progress {
                    if !self.stopped { self.progress = text; self.fraction = event.fraction }
                    return
                }
                self.process = nil
                self.progress = nil
                self.fraction = nil
                if self.stopped { self.info = Event(message: "Stopped"); return }
                if let error = event.error { self.failure = error; return }
                if let options = event.settings { self.options = options; self.expanded = options.expanded }
                if let saved = event.shortlist { self.shortlist = saved }
                if let enabled = event.enabled { self.enabled = enabled }
                if let list = event.network { self.endpoints = list; self.checked = Date() }
                if event.books != nil {
                    self.results = event
                    self.page = args["page"] as? Int ?? 1
                    self.info = nil
                }
                if let prompt = event.prompt { self.ask(edition, prompt) }
                if let link = event.link {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(link, forType: .string)
                }
                if event.message != nil { self.info = event }
            }
        } catch {
            progress = nil
            failure = error.localizedDescription
        }
    }

    func stop() {
        guard let process, process.isRunning else { return }
        stopped = true
        progress = "Stopping…"
        process.interrupt()
        Task {
            try? await Task.sleep(for: .seconds(5))
            if process.isRunning { process.terminate() }
        }
    }

    func search(_ next: Int = 1) {
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !term.isEmpty else { return }
        run("find", "Searching…", ["query":term, "page":next, "field":field, "expanded":expanded])
    }

    func ask(_ book: Edition?, _ message: String) { warning = message; confirm = book }

    func choose(_ book: Edition) {
        switch book.route {
        case "Join":
            ask(book, book.detail + "\n\nJoining re-encodes the audio once. Original tracks are kept in M4B Originals.")
        case "Link": run("copy", "Getting link…", edition: book)
        case "Active": tab = .downloads
        default: run("get", book.title, edition: book)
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
        let url = Engine.home.appendingPathComponent("queue.json")
        batch = await Task.detached(priority: .utility) { () -> Batch? in
            guard (try? url.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink) == false else { return nil }
            return try? JSONDecoder().decode(Batch.self, from: Data(contentsOf: url))
        }.value
    }
}
