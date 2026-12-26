import SwiftUI
import AppKit

@MainActor final class Store: ObservableObject {
    enum Tab { case search, wishlist, downloads, network }
    @Published var tab: Tab = .search
    @Published var options: Options?
    @Published var enabled = false
    @Published var account: SoulseekAccount?
    @Published var accountChecked: Date?
    @Published var accountError: String?
    @Published private(set) var soulseekStatus: String?
    private var sessionProcess: Process?
    @Published var audit: [AuditRow] = []
    @Published var auditSummary: String?
    @Published var shelfConnected = false
    @Published var shelfAutomatic = false
    @Published var shelfSummary: String?
    private var nextShelfCheck = Date.distantPast
    @Published var maintenance: String?
    @Published var wishes = [Wish]()
    @Published var completedWishes = [Wish]()
    @Published var wishlistCheck: WishlistCheck?
    @Published var wishlistSummary: String?
    var wishlistNetworkRetry: Date?
    var newWishIDs = Set<String>()
    var now: () -> Date = Date.init
    private var wishlistRead: Date?
    private var completedBatch = Set<String>()
    @Published var wishTitle = ""
    @Published var wishAuthor = ""
    @Published var authorFilter = ""
    @Published var showAuthorFilter = false
    let connection = NetworkChanges()
    @Published var offline = false
    var networkGeneration = 0
    @Published var query = ""
    @Published var field = "title"
    @Published var expanded = false
    enum ResultOrder: String, CaseIterable {
        case preferred = "Preferred"
        case smallest = "Completed size · Smallest first"
        case largest = "Completed size · Largest first"
        case network = "Network · A–Z"
        case reverseNetwork = "Network · Z–A"
    }
    @Published var results: Event? { didSet { updateEditions() } }
    @Published var resultOrder = ResultOrder.preferred { didSet { updateEditions() } }
    @Published var m4bOnly = false { didSet { updateEditions() } }
    private(set) var editions = [Edition]()

    // Preserve ticket IDs and avoid sorting again on every transfer progress update.
    private func updateEditions() {
        var rows = results?.books ?? []
        if m4bOnly { rows = rows.filter { $0.singleM4B == true } }
        switch resultOrder {
        case .preferred: break
        case .network: rows.sort { $0.source < $1.source }
        case .reverseNetwork: rows.sort { $0.source > $1.source }
        case .smallest, .largest:
            rows.sort { a, b in
                guard let left = a.completedBytes else { return false }
                guard let right = b.completedBytes else { return true }
                return resultOrder == .smallest ? left < right : left > right
            }
        }
        editions = rows
    }

    @Published var endpoints = [Endpoint]()
    @Published var excludedSources = Set<String>()
    @Published var checked: Date?
    private var recheckNetwork = false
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

    enum Operation: Hashable { case transfer(UUID), probe, foreground, account, network, wishlistCheck, shelfSync }
    struct Activity {
        let title: String
        var message: String
        var fraction: Double?
        var peerIdle: Int?
        var stopping = false
        var stalled: Bool { !stopping && (peerIdle ?? 0) >= 15 }
    }
    @Published private(set) var activities = [Operation: Activity]()
    private var processes = [Operation: Process]()
    var busy: Bool { activities.keys.contains { $0 != .network } }
    var foregroundBusy: Bool { activities[.foreground] != nil }
    var checkingNetwork: Bool { activities[.network] != nil }
    var running: [UUID] { downloads.compactMap { activities[.transfer($0.id)] == nil ? nil : $0.id } }
    var transferring: Bool { !running.isEmpty }
    var limit: Int { options?.limit ?? 3 }
    typealias Start = ([String: Any], @escaping @MainActor (Event) -> Void) throws -> Process
    private let start: Start

    @Published var downloads = [Download]()
    @Published var batchActions = [String: String]()
    let directory: URL?
    var deferred = Set<UUID>()
    var pumping = false
    var quitting = false

    init(directory: URL? = nil, start: @escaping Start = Engine.start) {
        self.directory = directory
        self.start = start
        restore()
    }

    var folder: URL? { options.map { URL(fileURLWithPath: $0.download, isDirectory: true) } }

    func save(_ updated: Options) {
        var new = updated
        let toggled = new.checksWishlist != options?.checksWishlist
        let scheduleChanged = toggled || new.checkHours != options?.checkHours
        let enabling = new.checksWishlist && toggled
        if enabling {
            new.wishlistNextCheck = now().timeIntervalSince1970
        } else if scheduleChanged || (new.checksWishlist && new.wishlistNextCheck == nil) {
            new.scheduleWishlist(from: now())
        }
        do {
            if let directory {
                try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                     attributes: [.posixPermissions: 0o700])
                try JSONEncoder().encode(new).write(to: directory.appendingPathComponent("settings.json"), options: .atomic)
            }
            if new.expanded != options?.expanded { expanded = new.expanded }
            if new.download != options?.download {
                results = nil
                audit = []
                auditSummary = nil
            }
            let connectionChanged = new.keepSoulseekOpen != options?.keepSoulseekOpen
            if scheduleChanged { wishlistNetworkRetry = nil }
            if toggled || new.download != options?.download { cancelWishlistCheck(reschedule: false) }
            options = new
            if !new.checksWishlist { newWishIDs.removeAll() }
            if enabling { checkWishlistIfDue() }
            if connectionChanged { syncSoulseek() }
            pump()
        } catch {
            // An overdue check must not restart on every refresh if the new deadline couldn't be saved.
            if options?.checksWishlist == true && new.wishlistNextCheck != options?.wishlistNextCheck {
                options?.checksWishlist = false
                options?.wishlistNextCheck = nil
                cancelWishlistCheck(reschedule: false)
                failure = "Automatic Wishlist checks paused for this session. " + error.localizedDescription
            } else {
                failure = error.localizedDescription
            }
        }
    }

    func run(_ action: String, _ label: String, _ args: [String: Any] = [:], edition: Edition? = nil,
             ticket: String? = nil, checkingWishes: Bool = false) {
        let job = (args["job"] as? String).flatMap(UUID.init(uuidString:))
        let op: Operation
        switch action {
        case "account": op = .account
        case "probe": op = .probe
        case "network": op = .network
        case "shelf-sync": op = .shelfSync
        default: op = checkingWishes ? .wishlistCheck : job.map(Operation.transfer) ?? .foreground
        }
        guard activities[op] == nil else { return }
        if action == "maintenance" {
            guard !transferring, activities[.shelfSync] == nil else { return }
            maintenance = args["command"] as? String
        }
        var payload = args
        payload["action"] = action
        let selection = ticket ?? results?.ticket
        let generation = networkGeneration
        if let edition { payload["id"] = edition.id; payload["ticket"] = selection }
        activities[op] = Activity(title: edition?.title ?? label, message: label)
        if op == .account { accountError = nil } else if op != .network && op != .shelfSync && !checkingWishes { failure = nil }
        if !checkingWishes && (action == "find" || action == "saved") { info = nil }
        do {
            processes[op] = try start(payload) { [weak self, args = args.filter { $0.key != "password" }] event in
                guard let self, let task = self.activities[op] else { return }
                if let text = event.progress {
                    guard !task.stopping else { return }
                    if let job, let i = self.downloads.firstIndex(where: { $0.id == job }) {
                        self.downloads[i].message = text
                        if let provider = event.provider { self.downloads[i].provider = provider }
                        self.downloads[i].fraction = event.fraction
                    }
                    let update = Activity(title: task.title, message: text, fraction: event.fraction, peerIdle: event.peerIdle)
                    self.activities[op] = update
                    if job != nil && update.stalled { self.pump() }
                    return
                }
                self.processes[op] = nil
                self.activities[op] = nil
                if let job {
                    self.finish(job, event, changedNetwork: generation != self.networkGeneration)
                    self.pump()
                    return
                }
                if let connected = event.shelfConnected { self.shelfConnected = connected }
                if let automatic = event.shelfAutomatic {
                    self.shelfAutomatic = automatic
                    self.shelfSummary = nil
                }
                if op == .shelfSync {
                    self.shelfSummary = event.error ?? event.shelfSummary
                    return
                }
                if action == "maintenance" {
                    defer { self.maintenance = nil; self.pump() }
                    if task.stopping { self.auditSummary = "Scan stopped."; return }
                    self.auditSummary = event.error ?? event.auditSummary
                    guard let rows = event.audit else { return }
                    if let selected = args["selected"] as? [String: String] {
                        self.audit.removeAll { selected[$0.id] != nil }
                        self.audit.append(contentsOf: rows)
                    } else {
                        self.audit = rows
                    }
                    for book in event.refreshed ?? [] { self.refreshCompleted(book) }
                    return
                }
                if task.stopping { return }
                if checkingWishes {
                    self.continueWishlistCheck(event, args: args)
                    return
                }
                if op == .network && self.recheckNetwork {
                    self.checkNetwork()
                    return
                }
                if op == .account {
                    self.accountError = event.error
                    if let profile = event.account {
                        self.account = profile
                        self.enabled = profile.enabled
                        self.accountChecked = Date()
                        self.syncSoulseek()
                    }
                    return
                }
                if let error = event.error {
                    self.failure = op == .probe ? "\(task.title) · \(error)" : error
                    return
                }
                if action == "saved", let id = args["release"] as? String {
                    self.retryBatch(id, selection: event)
                    return
                }
                if let options = event.settings { self.options = options; self.expanded = options.expanded }
                if let items = event.wishes {
                    if event.addedWishIDs != nil { self.wishlistRead = self.wishlistDate }
                    self.wishes = items
                    self.completedWishes = event.completedWishes ?? []
                    if args["command"] as? String == "add" {
                        if args["fromForm"] as? Bool == true {
                            self.wishTitle = ""
                            self.wishAuthor = ""
                        }
                        self.tab = .wishlist
                    }
                    if self.options?.checksWishlist == true, let added = event.addedWishIDs, !added.isEmpty {
                        self.newWishIDs.formUnion(added)
                        self.checkWishlistIfDue()
                    }
                }
                if let enabled = event.enabled {
                    self.enabled = enabled
                    self.syncSoulseek()
                }
                if let list = event.network {
                    if args["wishlistRefresh"] as? Bool == true {
                        self.endpoints = list + self.endpoints.filter { $0.source == nil }
                    } else {
                        self.endpoints = list
                        self.checked = args["searchOnly"] as? Bool == true ? nil : Date()
                    }
                }
                if event.books != nil { self.results = event }
                self.markUnavailable(event.unavailable)
                if let prompt = event.prompt, let edition, let selection {
                    self.confirm = Confirmation(edition: edition, ticket: selection, message: prompt)
                }
                if let link = event.link {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(link, forType: .string)
                }
                self.refreshCompleted(event, repairID: args["repairID"] as? String)
                if event.message != nil { self.info = event }
            }
        } catch {
            activities[op] = nil
            if action == "maintenance" {
                maintenance = nil
                auditSummary = error.localizedDescription
                pump()
            } else if op == .shelfSync {
                shelfSummary = error.localizedDescription
            } else if checkingWishes {
                endWishlistCheck(error.localizedDescription)
            } else if let job {
                finish(job, Event(error: error.localizedDescription))
            } else if op == .account { accountError = error.localizedDescription }
            else { failure = error.localizedDescription }
        }
    }

    // The idle login must never occupy a queue slot or block Settings, updates or quit.
    private func syncSoulseek() {
        guard !quitting, enabled, options?.keepSoulseekOpen == true else {
            if let process = sessionProcess { interrupt(process) }
            sessionProcess = nil
            soulseekStatus = nil
            return
        }
        guard sessionProcess == nil else { return }
        soulseekStatus = "Connecting to Soulseek…"
        do {
            let payload: [String: Any] = ["action": "soulseek-session", "parent": ProcessInfo.processInfo.processIdentifier]
            var session: Process?
            session = try start(payload) { [weak self] event in
                guard let self, let session, session === self.sessionProcess else { return }
                if let text = event.progress {
                    self.soulseekStatus = text
                    return
                }
                self.sessionProcess = nil
                self.soulseekStatus = event.error
                if let enabled = event.enabled { self.enabled = enabled }
            }
            sessionProcess = session
        } catch { soulseekStatus = "Could not start the Soulseek session." }
    }

    func wakeSoulseek() {
        if let sessionProcess { Engine.routeChanged(sessionProcess) }
    }

    func stop(_ op: Operation) {
        guard let process = processes[op] else { return }
        activities[op]?.stopping = true
        activities[op]?.message = "Stopping…"
        interrupt(process)
    }

    private func interrupt(_ process: Process) {
        guard process.isRunning else { return }
        process.interrupt()
        Task {
            try? await Task.sleep(for: .seconds(5))
            if process.isRunning { process.terminate() }
        }
    }

    func stopAll() {
        quitting = true
        cancelWishlistCheck()
        syncSoulseek()
        Array(processes.keys).forEach(stop)
    }

    func enabledSource(_ endpoint: Endpoint) -> Bool {
        endpoint.source != nil && (endpoint.source != "soulseek" || enabled)
    }

    func available(_ endpoint: Endpoint) -> Bool {
        !offline && endpoint.reachable && enabledSource(endpoint)
    }

    var selectedSources: [String] {
        endpoints.compactMap { row in
            guard let source = row.source, available(row), !excludedSources.contains(source) else { return nil }
            return source
        }
    }

    func search() {
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        let sources = selectedSources
        guard !term.isEmpty, !sources.isEmpty else { return }
        run("find", "Searching…",
            ["query":term, "sources":sources, "field":field, "expanded":expanded,
             "author":field == "title" ? authorFilter : "", "queue":false, "literal":false])
    }

    func find(_ wish: Wish, saved: Bool = false) {
        query = wish.title
        authorFilter = wish.author
        showAuthorFilter = !wish.author.isEmpty
        field = "title"
        tab = .search
        results = nil
        if saved { run("saved", "Reading saved editions…", ["wish":wish.id]) }
        else { searchWish(wish, queue: false) }
    }

    func wishlist(_ command: String = "list", id: String = "", book: Edition? = nil, path: String? = nil) {
        if command == "clear" || command == "remove" { cancelWishlistCheck() }
        if let book, book.author.isEmpty || book.author == "Unknown author" {
            wishTitle = book.title
            wishAuthor = ""
            tab = .wishlist
            return
        }
        wishlistRead = wishlistDate
        info = nil
        var args: [String: Any] = ["command":command, "wish":id, "title":book?.title ?? wishTitle,
                                  "author":book?.author ?? wishAuthor, "fromForm":book == nil]
        args["path"] = path
        run("wishlist", "Updating wishlist…", args)
    }

    func accept(_ request: Confirmation) {
        if let job = request.job { resume(job) }
        else { enqueue(request.edition, ticket: request.ticket, force: true) }
    }

    func choose(_ book: Edition) {
        switch book.route {
        case "Join":
            if let ticket = results?.ticket {
                let notice = options?.cleanupEnabled == false ? "Original tracks are kept in M4B Originals." :
                    "New source tracks go to Trash if the book passes verification with complete metadata."
                confirm = Confirmation(edition: book, ticket: ticket,
                    message: book.detail + "\n\nJoining re-encodes the audio once. " + notice)
            }
        case "Link": run("copy", "Getting link…", edition: book)
        case "Active": tab = .downloads
        case "Saved": run("get", "Inspecting…", edition: book)
        default:
            if let ticket = results?.ticket { enqueue(book, ticket: ticket) }
        }
    }

    func checkNetwork() {
        // A route, tab or account change can invalidate an in-flight check.
        recheckNetwork = checkingNetwork
        guard !recheckNetwork else { return }
        run("network", "Checking providers…", ["searchOnly": tab != .network])
    }

    func file(_ action: String) {
        let panel = NSOpenPanel()
        panel.directoryURL = folder
        panel.message = action == "repair" ? "Choose an M4B to repair" : "Inspect an M4B"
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

    private var wishlistDate: Date? {
        try? directory?.appendingPathComponent("wishlist.json")
            .resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate
    }

    func syncShelfIfDue() {
        guard shelfConnected, shelfAutomatic, !quitting, !busy, !offline, let directory,
              now() >= nextShelfCheck else { return }
        nextShelfCheck = now().addingTimeInterval(60)
        let folder = directory.appendingPathComponent("Shelf Sync")
        guard let entries = try? FileManager.default.contentsOfDirectory(atPath: folder.path),
              entries.contains(where: { $0.hasSuffix(".json") }) else { return }
        run("shelf-sync", "Syncing Audiobookshelf…")
    }

    func refreshBatch() async {
        // The terminal can enable or disable Soulseek while the app is running.
        if let directory, options != nil, !quitting, !foregroundBusy, activities[.account] == nil {
            let on = FileManager.default.fileExists(atPath: directory.appendingPathComponent("soulseek.on").path)
            if enabled != on {
                enabled = on
                syncSoulseek()
            }
        }
        if downloads.contains(where: { $0.retryAt != nil }) { pump() }
        guard let url = directory?.appendingPathComponent("queue.json") else { return }
        batch = await Task.detached(priority: .utility) { () -> Batch? in
            guard (try? url.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink) == false else { return nil }
            return try? JSONDecoder().decode(Batch.self, from: Data(contentsOf: url))
        }.value
        checkWishlistIfDue()
        syncShelfIfDue()
        // A terminal session or the independent batch can finish while this tab is open.
        guard !foregroundBusy, !quitting else { return }
        let completed = Set(batchItems.compactMap { $0.stage == "completed" ? $0.id : nil })
        let newCompletions = !completed.isSubset(of: completedBatch)
        completedBatch = completed
        if newCompletions || (tab == .wishlist && wishlistRead != wishlistDate) {
            wishlistRead = wishlistDate
            run("wishlist", "Refreshing wishlist…")
        }
    }
}
