import XCTest
@testable import M4BFinder

final class Tests: XCTestCase {
    @MainActor func testResultControlsKeepOriginalIDsAndUnknownSizesLast() throws {
        let store = Store { _, _ in XCTFail("Unexpected provider request"); return Process() }
        let json = #"""
        {"ticket":"original","books":[
          {"id":0,"title":"Unknown","author":"","narrator":"","source":"Bay","route":"Link","detail":"","collection":false},
          {"id":1,"title":"Large","author":"","narrator":"","source":"Soulseek","route":"Saved","detail":"","collection":false,"completedBytes":5000000000,"singleM4B":true},
          {"id":2,"title":"Split","author":"","narrator":"","source":"Bay","route":"Join","detail":"","collection":false,"completedBytes":100,"singleM4B":false},
          {"id":3,"title":"Small","author":"","narrator":"","source":"Shelf","route":"Direct","detail":"","collection":false,"completedBytes":100,"singleM4B":true}
        ]}
        """#
        store.results = try JSONDecoder().decode(Event.self, from: Data(json.utf8))
        func ids() -> [Int] { store.editions.map(\.id) }
        store.resultOrder = .smallest
        XCTAssertEqual(ids(), [2, 3, 1, 0])
        store.resultOrder = .largest
        XCTAssertEqual(ids(), [1, 2, 3, 0])
        store.resultOrder = .reverseNetwork
        XCTAssertEqual(ids(), [1, 3, 0, 2])
        store.resultOrder = .network
        XCTAssertEqual(ids(), [0, 2, 3, 1])
        store.m4bOnly = true
        XCTAssertEqual(ids(), [3, 1])
        store.results?.books?[3].route = "Saved"
        XCTAssertEqual(store.editions.first?.route, "Saved")
        store.resultOrder = .preferred
        store.m4bOnly = false
        XCTAssertEqual(ids(), [0, 1, 2, 3])
        XCTAssertEqual(store.results?.ticket, "original")
    }

    @MainActor func testResultsKeepChapterWarningsAndUseOneSize() {
        var facts = ["Author": "Jo", "Language": "English", "Edition": "Abridged", "Files": "2 M4A tracks",
                     "Chapters": "0 chapters", "Source size": "30 MB", "Joined size": "≈52 MB", "Size": "120 MB"]
        XCTAssertEqual(BookFacts.summaryFields(facts, listing: true).map(\.value),
                       ["English", "Abridged", "2 M4A tracks", "0 chapters", "≈52 MB joined"])
        facts["Joined size"] = nil
        XCTAssertEqual(BookFacts.summaryFields(facts, listing: true).last?.value, "30 MB source")
        facts["Source size"] = nil
        XCTAssertEqual(BookFacts.summaryFields(facts, listing: false).map(\.value),
                       ["Jo", "English", "0 chapters", "120 MB"])
        facts["Language"] = nil
        XCTAssertEqual(BookFacts.summaryFields(facts, listing: true).first?.key, "Edition")
    }

    func testEngineProgress() throws {
        let event = try JSONDecoder().decode(Event.self, from: Data(#"{"progress":"Writing audio","fraction":0.55}"#.utf8))
        XCTAssertEqual(event.fraction, 0.55)
        XCTAssertNil(event.error)
    }

    func testQueueStaleness() {
        let now = Date().timeIntervalSince1970
        XCTAssertTrue(Batch(updated: now, running: true, items: []).live)
        XCTAssertFalse(Batch(updated: now - 50, running: true, items: []).live)
        XCTAssertFalse(Batch(updated: now, running: false, items: []).live)
    }

    func testLaunchCheckRespectsActivityOptOutAndExistingChecks() {
        var check = LaunchCheck()
        XCTAssertFalse(check.take(automatic: true, busy: true, available: true))
        XCTAssertTrue(check.take(automatic: true, busy: false, available: true))
        XCTAssertFalse(check.take(automatic: true, busy: false, available: true))
        var disabled = LaunchCheck(), underway = LaunchCheck()
        XCTAssertFalse(disabled.take(automatic: false, busy: false, available: true))
        XCTAssertFalse(underway.take(automatic: true, busy: false, available: false))
    }

    func testSharedPreferences() throws {
        let data = Data(#"{"download":"/a","share":"/b","sharing":false,"repair":true,"auto":true,"expanded":false,"names":true,"artwork":true,"hide":true}"#.utf8)
        var options = try JSONDecoder().decode(Options.self, from: data)
        XCTAssertNotEqual(options.download, options.share)
        XCTAssertEqual(options.limit, 3)
        XCTAssertFalse(options.keepSoulseekOpen)
        XCTAssertTrue(options.cleanupEnabled)
        XCTAssertTrue(options.trimmingEnabled)
        options.trimmingEnabled = false
        XCTAssertFalse(options.trimmingEnabled)
        options.cleanupEnabled = false
        XCTAssertEqual(options.originalsFolder, "/M4B Originals")
        options.originalsFolder = "/b/backups"
        XCTAssertFalse(options.separateOriginals)
        options.originalsFolder = "/a"
        XCTAssertFalse(options.separateOriginals)
        options.originalsFolder = "/archive"
        XCTAssertTrue(options.separateOriginals)
        XCTAssertEqual(try JSONDecoder().decode(Options.self, from: JSONEncoder().encode(options)), options)
        options.download = "/local/books"
        XCTAssertEqual(options.originalsFolder, "/archive")
        options.originals = nil
        XCTAssertEqual(options.originalsFolder, "/local/M4B Originals")
    }
}

@MainActor final class ConcurrentSearchTests: XCTestCase {
    func testSoulseekJoinNeedsExplicitConfirmation() async {
        let store = Store { _, _ in XCTFail("Unexpected automatic transfer"); return Process() }
        var join = edition
        join.route = "Join"
        store.results = Event(books: [join], ticket: "folder")
        store.choose(join)
        XCTAssertEqual(store.confirm?.ticket, "folder")
        XCTAssertTrue(store.confirm?.message.contains("re-encodes") == true)
        XCTAssertTrue(store.confirm?.message.contains("Trash") == true)
        XCTAssertTrue(store.downloads.isEmpty)
    }

    let shelf = Endpoint(name: "I Am Going To Read", state: "Reachable", detail: "", ms: 5, source: "shelf")
    let edition = Edition(id: 0, title: "First", author: "Someone", narrator: "",
                          source: "Soulseek", route: "Soulseek", detail: "", collection: false)
    var requests: [[String: Any]] = []
    var replies: [@MainActor (Event) -> Void] = []

    func testNetworkFiltersFollowAvailabilityAndKeepManualChoices() async throws {
        let store = Store { payload, reply in
            self.requests.append(payload)
            self.replies.append(reply)
            return Process()
        }
        store.query = "Orbit"
        store.checkNetwork()
        XCTAssertEqual(requests[0]["searchOnly"] as? Bool, true)
        XCTAssertFalse(store.foregroundBusy)
        store.search()
        XCTAssertEqual(requests.count, 1)
        let data = Data(#"""
        {"network":[
            {"source":"shelf","name":"I Am Going To Read","state":"Reachable","detail":"","ms":5},
            {"source":"golden","name":"Golden Audiobooks","state":"Reachable","detail":"","ms":3},
            {"source":"bay","name":"AudioBook Bay","state":"Waiting","detail":"Cooldown","ms":0},
            {"source":"soulseek","name":"Soulseek","state":"Off","detail":"","ms":0},
            {"source":"archive","name":"Internet Archive","state":"Reachable","detail":"","ms":3}
        ]}
        """#.utf8)
        replies[0](try JSONDecoder().decode(Event.self, from: data))
        XCTAssertEqual(store.selectedSources, ["shelf", "golden", "archive"])
        XCTAssertFalse(store.available(store.endpoints[2]))
        store.excludedSources.formUnion(["shelf", "archive"])
        store.search()
        XCTAssertEqual(requests[1]["sources"] as? [String], ["golden"])
        XCTAssertNil(requests[1]["page"])
        replies[1](Event(books: [], unavailable: ["golden": "Timed out"]))
        XCTAssertTrue(store.selectedSources.isEmpty)
        XCTAssertEqual(store.endpoints[1].detail, "Timed out")

        store.tab = .network
        store.checkNetwork()
        XCTAssertEqual(requests[2]["searchOnly"] as? Bool, false)
        let bay = Endpoint(name: "AudioBook Bay", state: "Reachable", detail: "", ms: 2, source: "bay")
        let metadata = Endpoint(name: "Open Library", state: "Reachable", detail: "", ms: 4)
        replies[2](Event(network: [shelf, bay, metadata]))
        XCTAssertEqual(store.selectedSources, ["bay"])
        store.excludedSources.insert("bay")
        store.search()
        XCTAssertEqual(requests.count, 3)
        store.tab = .search
        store.networkChanged()
        XCTAssertEqual(requests[3]["searchOnly"] as? Bool, true)
        replies[3](Event(network: [shelf, bay]))
        XCTAssertTrue(store.selectedSources.isEmpty)
    }

    func testNewCheckSupersedesPendingAvailabilityAndSoulseekOffTakesEffectImmediately() async {
        let store = Store { payload, reply in
            self.requests.append(payload)
            self.replies.append(reply)
            return Process()
        }
        store.checkNetwork()
        store.tab = .network
        store.checkNetwork()
        XCTAssertEqual(requests.count, 1)
        replies[0](Event(network: [shelf]))
        XCTAssertEqual(requests[1]["searchOnly"] as? Bool, false)
        XCTAssertTrue(store.endpoints.isEmpty)
        store.enabled = true
        replies[1](Event(network: [Endpoint(name: "Soulseek", state: "Reachable", detail: "", ms: 1, source: "soulseek")]))
        XCTAssertEqual(store.selectedSources, ["soulseek"])
        store.enabled = false
        XCTAssertTrue(store.selectedSources.isEmpty)
        store.enabled = true
        store.networkChanged(.offline)
        XCTAssertTrue(store.selectedSources.isEmpty)
        store.networkChanged(.initial)
        XCTAssertTrue(store.checkingNetwork)
        XCTAssertEqual(store.networkGeneration, 0)
    }

    func testRouteChangeWakesSessionWithDownloadRetriesDisabled() async throws {
        let session = Process(), input = Pipe(), output = Pipe()
        session.executableURL = URL(fileURLWithPath: "/bin/cat")
        session.standardInput = input
        session.standardOutput = output
        let store = Store { payload, reply in
            self.requests.append(payload)
            self.replies.append(reply)
            guard payload["action"] as? String == "soulseek-session" else { return Process() }
            try session.run()
            try Engine.send(Data("{}".utf8), to: input.fileHandleForWriting, session: true)
            return session
        }
        defer { input.fileHandleForWriting.closeFile() }
        let options = Options(download: "/a", share: "/b", sharing: true, auto: true,
                              artwork: true, names: true, repair: true, expanded: false, hide: true,
                              retryOnNetworkChange: false, stayConnected: true)
        store.run("settings", "Opening")
        replies[0](Event(settings: options, enabled: true))
        store.networkChanged()
        input.fileHandleForWriting.closeFile()
        let received = try output.fileHandleForReading.readToEnd()
        XCTAssertEqual(received, Data("{}\n\n".utf8))
        XCTAssertEqual(requests.count, 2)
        XCTAssertEqual(store.networkGeneration, 0)
        store.stopAll()
    }

    func testQuietSessionCannotHoldAnotherHelpersReply() async throws {
        func reader(_ reply: @escaping @MainActor (Event) -> Void) throws -> FileHandle {
            let process = Process(), input = Pipe(), output = Pipe()
            process.executableURL = URL(fileURLWithPath: "/bin/cat")
            process.standardInput = input
            process.standardOutput = output
            try process.run()
            Engine.observe(process, output: output.fileHandleForReading, update: reply)
            return input.fileHandleForWriting
        }
        let ready = expectation(description: "Session connected")
        let session = try reader { if $0.progress == "Connected" { ready.fulfill() } }
        defer { session.closeFile() }
        session.write(Data("{\"progress\":\"Connected\"}\n".utf8))
        await fulfillment(of: [ready], timeout: 3)

        let finished = expectation(description: "Reply while the session pipe stays open")
        var messages = [String]()
        let job = try reader { event in
            if let progress = event.progress { messages.append(progress) }
            else {
                XCTAssertEqual(event.message, "Done")
                finished.fulfill()
            }
        }
        let data = Data("ignored\n{\"progress\":\"One…\"}\n{\"progress\":\"Two\"}\n{\"message\":\"Done\"}".utf8)
        let split = try XCTUnwrap(data.firstIndex(of: 0xe2)) + 1
        job.write(data.prefix(split))
        try await Task.sleep(for: .milliseconds(50))
        job.write(data.dropFirst(split))
        job.closeFile()
        await fulfillment(of: [finished], timeout: 3)
        XCTAssertEqual(messages, ["One…", "Two"])
    }

    func testAppOwnedSessionIsOptInAndIndependentOfWork() async throws {
        let store = Store { payload, reply in
            self.requests.append(payload)
            self.replies.append(reply)
            return Process()
        }
        var options = Options(download: "/a", share: "/b", sharing: false, auto: true,
                              artwork: true, names: true, repair: true, expanded: false, hide: true)
        store.enabled = true
        store.save(options)
        XCTAssertTrue(requests.isEmpty)
        options.keepSoulseekOpen = true
        store.run("settings", "Opening")
        replies[0](Event(settings: options, enabled: true))
        XCTAssertEqual(requests[1]["action"] as? String, "soulseek-session")
        XCTAssertEqual(requests[1]["parent"] as? Int32, ProcessInfo.processInfo.processIdentifier)
        XCTAssertNil(requests[1]["password"])
        replies[1](Event(progress: "Signed in"))
        XCTAssertEqual(store.soulseekStatus, "Signed in")
        XCTAssertFalse(store.busy)
        options.sharing = true
        store.save(options)
        XCTAssertEqual(requests.count, 2)
        store.run("find", "Searching")
        XCTAssertTrue(store.foregroundBusy)
        replies[2](Event(books: []))
        store.run("soulseek", "Off", ["enable": false])
        replies[3](Event(enabled: false))
        XCTAssertNil(store.soulseekStatus)
        store.save(options)
        XCTAssertEqual(requests.count, 4)
        store.run("soulseek", "On", ["enable": true])
        replies[4](Event(enabled: true))
        replies[5](Event(progress: "Reconnected"))
        replies[1](Event(error: "Late error"))
        XCTAssertEqual(store.soulseekStatus, "Reconnected")
        store.stopAll()
        replies[5](Event(progress: "Late progress"))
        XCTAssertNil(store.soulseekStatus)
        XCTAssertFalse(store.busy)
    }

    func testFallbackProviderTracksProgressAndSurvivesRestart() async throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let store = Store(directory: root) { _, reply in
            self.replies.append(reply)
            return Process()
        }
        store.enqueue(edition, ticket: "a")
        XCTAssertEqual(store.downloads.first?.sourceLabel, "Soulseek · P2P")
        replies[0](Event(progress: "Getting file", provider: "AudioBook Bay"))
        XCTAssertEqual(store.downloads.first?.sourceLabel, "AudioBook Bay · BitTorrent")
        replies[0](Event(path: "/First.m4b", provider: "Golden Audiobooks"))
        XCTAssertEqual(Store(directory: root).downloads.first?.sourceLabel, "Golden Audiobooks · HTTPS")
        XCTAssertEqual(transferLabel("Internet Archive"), "Internet Archive · HTTPS")
        XCTAssertEqual(transferLabel("I Am Going To Read"), "I Am Going To Read · HTTPS")
    }

    func testNewResultsCannotRetargetAPeerPrompt() async throws {
        let store = Store { payload, reply in
            self.requests.append(payload)
            self.replies.append(reply)
            return Process()
        }
        store.results = Event(books: [edition], ticket: "original")
        store.choose(edition)
        replies[0](Event(progress: "Waiting for peer", fraction: 0.12))
        XCTAssertTrue(store.transferring)
        XCTAssertFalse(store.foregroundBusy)
        store.query = "Second"
        store.endpoints = [shelf]
        store.search()
        XCTAssertTrue(store.foregroundBusy)
        XCTAssertEqual(requests[1]["query"] as? String, "Second")
        replies[1](Event(books: [], ticket: "new"))
        XCTAssertTrue(store.busy)
        XCTAssertFalse(store.foregroundBusy)
        XCTAssertEqual(store.activities[.transfer(store.downloads[0].id)]?.fraction, 0.12)
        replies[0](Event(prompt: "Try anyway?"))
        let confirmation = try XCTUnwrap(store.confirm)
        store.accept(confirmation)
        XCTAssertEqual(requests[2]["ticket"] as? String, "original")
        XCTAssertEqual(store.results?.ticket, "new")
        replies[2](Event(message: "Complete"))
        XCTAssertFalse(store.busy)
    }

    func testStoppingEitherOperationLeavesOtherRunning() async throws {
        for index in 0...1 {
            var children: [Process] = []
            defer { for child in children where child.isRunning { child.terminate() } }
            let store = Store { _, reply in
                self.replies.append(reply)
                let child = Process()
                child.executableURL = URL(fileURLWithPath: "/bin/sleep")
                child.arguments = ["20"]
                try child.run()
                children.append(child)
                return child
            }
            replies = []
            store.results = Event(ticket: "original")
            store.choose(edition)
            store.query = "Second"
            store.endpoints = [shelf]
            store.search()
            XCTAssertEqual(children.count, 2)
            store.stop(index == 0 ? .transfer(store.downloads[0].id) : .foreground)
            for _ in 0..<50 where children[index].isRunning { try await Task.sleep(for: .milliseconds(20)) }
            XCTAssertFalse(children[index].isRunning)
            XCTAssertTrue(children[1 - index].isRunning)
            replies[index](Event(error: "Interrupted"))
            XCTAssertNil(store.failure)
            XCTAssertTrue(store.busy)
            replies[1 - index](Event(message: "Complete"))
            XCTAssertFalse(store.busy)
        }
    }
}

@MainActor final class DownloadTests: XCTestCase {
    var requests: [[String: Any]] = []
    var replies: [@MainActor (Event) -> Void] = []
    func makeStore(_ directory: URL? = nil) -> Store {
        Store(directory: directory) { payload, reply in
            self.requests.append(payload)
            self.replies.append(reply)
            return Process()
        }
    }
    func book(_ name: String) -> Edition {
        Edition(id: 0, title: name, author: "Writer", narrator: "", source: "Shelf",
                route: "Direct", detail: "", collection: false)
    }
    func settings(_ limit: Int) -> Options {
        Options(download: "/books", share: "/share", sharing: false, auto: true, artwork: true,
                names: true, repair: true, expanded: false, hide: true, concurrentDownloads: limit)
    }
    func testRetainedDownloadSurvivesRestartAndOnlyRunsLocalActions() async throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let first = makeStore(root)
        first.enqueue(book("Orbit"), ticket: "first")
        let id = try XCTUnwrap(first.running.first)
        let saved = root.appendingPathComponent("Transfers/\(id.uuidString)/unverified.part")
        try FileManager.default.createDirectory(at: saved.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data("fixture".utf8).write(to: saved)
        replies[0](try JSONDecoder().decode(Event.self, from: Data(#"{"error":"Bad index","retained":true}"#.utf8)))
        let store = makeStore(root)
        XCTAssertEqual(store.downloads.first?.recovery, .verify)
        store.resume(id)
        XCTAssertEqual(requests[1]["action"] as? String, "recover")
        XCTAssertEqual(requests[1]["mode"] as? String, "verify")
        replies[1](Event(error: "Still invalid"))
        XCTAssertTrue(FileManager.default.fileExists(atPath: saved.path))
        store.resume(id, recovery: .repair)
        XCTAssertEqual(requests[2]["action"] as? String, "recover")
        XCTAssertEqual(requests[2]["mode"] as? String, "repair")
        XCTAssertEqual(requests[2]["job"] as? String, id.uuidString)
        replies[2](Event(path: "/Orbit.m4b"))
        XCTAssertEqual(store.downloads.first?.stage, .completed)
        XCTAssertNil(store.downloads.first?.recovery)
        XCTAssertFalse(FileManager.default.fileExists(atPath: saved.path))
    }

    func testPauseResumeAndRemoveWithOtherBookQueued() async throws {
        let store = makeStore()
        store.options = settings(1)
        store.results = Event(ticket: "first")
        store.choose(book("A"))
        XCTAssertEqual(store.tab, .downloads)
        let first = try XCTUnwrap(store.running.first)
        store.tab = .search
        store.results = Event(ticket: "second")
        store.choose(book("B"))
        store.choose(book("B"))
        XCTAssertEqual(store.tab, .downloads)
        XCTAssertEqual(store.downloads.count, 2)
        XCTAssertEqual(requests.count, 1)
        let second = store.downloads[1].id
        replies[0](Event(progress: "Downloading", fraction: 0.43))
        store.pause(first)
        XCTAssertEqual(store.downloads[0].stage, .pausing)
        replies[0](Event(error: "Stopped"))
        XCTAssertEqual(store.downloads[0].stage, .paused)
        XCTAssertEqual(store.downloads[0].fraction, 0.43)
        XCTAssertEqual(store.running.first, second)
        XCTAssertEqual(requests[1]["ticket"] as? String, "second")
        store.resume(first)
        store.remove(second)
        XCTAssertEqual(store.downloads[1].stage, .removing)
        replies[1](Event(error: "Stopped"))
        XCTAssertEqual(store.downloads.count, 1)
        XCTAssertEqual(store.running.first, first)
        XCTAssertEqual(requests[2]["ticket"] as? String, "first")
        XCTAssertEqual(requests[2]["job"] as? String, first.uuidString)
        replies[2](Event(error: "Failed"))
        XCTAssertNil(store.running.first)
        XCTAssertEqual(store.downloads[0].stage, .failed)
        store.resume(first)
        XCTAssertEqual(requests.count, 4)
        store.remove(first)
        replies[3](Event(error: "Stopped"))
        XCTAssertTrue(store.downloads.isEmpty)
        XCTAssertFalse(store.busy)
    }

    func testRestoreAndClearNeverDeleteAudioOrPendingJobs() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = makeStore(dir)
        store.options = settings(1)
        store.results = Event(ticket: "old")
        store.choose(book("A"))
        store.choose(book("B"))
        store.choose(book("C"))
        let current = try XCTUnwrap(store.running.first)
        let checkpoint = dir.appendingPathComponent("Transfers/" + current.uuidString)
        try FileManager.default.createDirectory(at: checkpoint, withIntermediateDirectories: true)
        let audio = dir.appendingPathComponent("A.m4b")
        try Data("audio".utf8).write(to: audio)
        let last = store.downloads[2].id
        store.pause(last)
        replies[0](Event(message: "Saved", path: audio.path))
        XCTAssertFalse(FileManager.default.fileExists(atPath: checkpoint.path))
        XCTAssertEqual(store.downloads.map(\.stage), [.completed, .running, .paused])
        let restored = makeStore(dir)
        XCTAssertEqual(restored.downloads.map(\.stage), [.completed, .paused, .paused])
        XCTAssertFalse(restored.busy)
        restored.clearCompleted()
        XCTAssertEqual(restored.downloads.count, 2)
        XCTAssertEqual(try Data(contentsOf: audio), Data("audio".utf8))
        restored.remove(last)
        let remaining = makeStore(dir)
        XCTAssertEqual(remaining.downloads.map(\.edition.title), ["B"])
        remaining.resume(remaining.downloads[0].id)
        XCTAssertEqual(requests.last?["ticket"] as? String, "old")
        XCTAssertTrue(remaining.transferring)
    }

    func testBatchActionsStaySeparate() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = makeStore(dir)
        store.batch = Batch(updated: Date().timeIntervalSince1970, running: true, items: [
            .init(title: "One", status: "", fraction: 0.2, id: "a", stage: "running"),
            .init(title: "Two", status: "", fraction: 1, id: "b", stage: "completed")
        ])
        store.controlBatch("a", "pause")
        store.clearCompleted()
        XCTAssertEqual(store.batchItems.map(\.title), ["One"])
        XCTAssertEqual(makeStore(dir).batchActions, ["a":"pause", "b":"remove"])
        store.controlBatch("a", "resume")
        XCTAssertEqual(makeStore(dir).batchActions["a"], "resume")
    }

    func testRetryWaitsForStalledWorkerAndKeepsTheSameJob() async throws {
        let store = makeStore()
        store.enqueue(book("Orbit"), ticket: "original")
        let id = store.downloads[0].id
        replies[0](Event(progress: "Receiving", peerIdle: 14))
        store.retry(id)
        XCTAssertEqual(store.downloads[0].stage, .running)
        replies[0](Event(progress: "Waiting", fraction: 0.8, peerIdle: 15))
        XCTAssertTrue(store.stalled(store.downloads[0]))
        store.retry(id)
        store.retry(id)
        XCTAssertEqual(store.downloads[0].stage, .yielding)
        XCTAssertEqual(requests.count, 1)
        replies[0](Event(error: "Interrupted"))
        XCTAssertEqual(requests.count, 2)
        XCTAssertEqual(requests[1]["job"] as? String, id.uuidString)
        XCTAssertEqual(requests[1]["ticket"] as? String, "original")
        replies[1](Event(progress: "Waiting", peerIdle: 20))
        store.retry(id)
        replies[1](Event(path: "/finished.m4b"))
        XCTAssertEqual(store.downloads[0].stage, .completed)
        XCTAssertEqual(requests.count, 2)
    }

    func testBatchRetryMovesOnlyTheRequestedEditionIntoTheNativeQueue() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = makeStore(dir)
        let id = String(repeating: "a", count: 40)
        let item = Batch.Item(title: "Orbit", status: "100.0% · No connected peers · retry in 1:23",
                              fraction: 1, id: id, stage: "running")
        store.batch = Batch(updated: 0, running: true, items: [item])
        store.retryBatch(id)
        XCTAssertTrue(requests.isEmpty)
        store.batch = Batch(updated: Date().timeIntervalSince1970, running: true, items: [item])
        store.results = Event(ticket: "unrelated")
        store.retryBatch(id)
        XCTAssertEqual(requests[0]["release"] as? String, id)
        replies[0](Event(books: [], ticket: "missing"))
        XCTAssertTrue(store.batchActions.isEmpty)
        XCTAssertTrue(store.downloads.isEmpty)
        var edition = book("Orbit")
        edition.route = "Resume"
        let selection = Event(books: [edition], ticket: "matched")
        store.retryBatch(id)
        store.controlBatch(id, "pause")
        replies[1](selection)
        XCTAssertTrue(store.downloads.isEmpty)
        store.controlBatch(id, "resume")
        store.retryBatch(id)
        replies[2](selection)
        XCTAssertEqual(requests.count, 4)
        XCTAssertEqual(requests[3]["ticket"] as? String, "matched")
        XCTAssertEqual(store.results?.ticket, "unrelated")
        XCTAssertTrue(store.batchItems.isEmpty)
        let restored = makeStore(dir)
        XCTAssertEqual(restored.batchActions[id], "remove")
        XCTAssertEqual(restored.downloads.map(\.ticket), ["matched"])
    }

    func testBatchKeepsItsJobIfHandoffCannotBeSaved() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = makeStore(dir)
        let item = Batch.Item(title: "Orbit", status: "No progress · retry in 4:00",
                              fraction: 0.3, id: "a", stage: "running")
        store.batch = Batch(updated: Date().timeIntervalSince1970, running: true, items: [item])
        var edition = book("Orbit")
        edition.route = "Resume"
        for file in ["downloads.json", "batch-actions.json"] {
            let blocked = dir.appendingPathComponent(file)
            try FileManager.default.createDirectory(at: blocked, withIntermediateDirectories: true)
            store.retryBatch("a", selection: Event(books: [edition], ticket: "chosen"))
            XCTAssertNotNil(store.failure)
            XCTAssertTrue(store.downloads.isEmpty)
            XCTAssertTrue(store.canRetryBatch(item))
            XCTAssertTrue(requests.isEmpty)
            try FileManager.default.removeItem(at: blocked)
            XCTAssertTrue(makeStore(dir).downloads.isEmpty)
        }
    }

    func testParallelTransfersAndLiveLimitChanges() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = makeStore(dir)
        XCTAssertEqual(store.limit, 3)
        for name in ["One", "Two", "Three", "Four", "Five", "Six"] {
            store.results = Event(ticket: name)
            store.choose(book(name))
        }
        XCTAssertEqual(requests.count, 3)
        XCTAssertEqual(Set(store.running).count, 3)
        replies[0](Event(progress: "First", fraction: 0.4))
        replies[1](Event(progress: "Second", fraction: 0.7))
        store.save(settings(4))
        XCTAssertEqual(store.running.count, 4)
        XCTAssertEqual(requests[3]["ticket"] as? String, "Four")
        store.save(settings(2))
        let saved = try JSONDecoder().decode(Options.self, from: Data(contentsOf: dir.appendingPathComponent("settings.json")))
        XCTAssertEqual(saved.limit, 2)
        XCTAssertEqual(store.running.count, 4)
        store.pause(store.downloads[1].id)
        replies[1](Event(error: "Stopped"))
        XCTAssertEqual(store.downloads[1].fraction, 0.7)
        XCTAssertEqual(store.downloads[0].fraction, 0.4)
        replies[3](Event(path: "/Four.m4b"))
        XCTAssertEqual(store.running.count, 2)
        XCTAssertEqual(requests.count, 4)
        store.remove(store.downloads[2].id)
        replies[2](Event(error: "Stopped"))
        XCTAssertEqual(requests[4]["ticket"] as? String, "Five")
        XCTAssertEqual(store.running.count, 2)
        replies[0](Event(path: "/One.m4b"))
        XCTAssertEqual(requests[5]["ticket"] as? String, "Six")
        XCTAssertEqual(store.downloads.filter { $0.stage == .completed }.map(\.edition.title), ["One", "Four"])
        store.clearCompleted()
        XCTAssertEqual(store.downloads.map(\.edition.title), ["Two", "Five", "Six"])
        XCTAssertEqual(store.running.count, 2)
        XCTAssertEqual(settings(-10).limit, 1)
        XCTAssertEqual(settings(50).limit, 8)
    }

    func testPeerWaitGivesFreshWorkATurnEvenAtLimitOne() async throws {
        let store = makeStore()
        store.options = settings(1)
        store.results = Event(ticket: "peer")
        store.choose(book("A"))
        let id = store.downloads[0].id
        replies[0](Event(progress: "Waiting", peerIdle: 15))
        XCTAssertEqual(store.downloads[0].stage, .running)
        store.results = Event(ticket: "other")
        store.choose(book("B"))
        XCTAssertEqual(store.downloads[0].stage, .yielding)
        XCTAssertEqual(requests.count, 1)
        replies[0](Event(error: "Stopped"))
        XCTAssertEqual(requests[1]["ticket"] as? String, "other")
        XCTAssertEqual(store.downloads[0].stage, .queued)
        replies[1](Event(progress: "Waiting", peerIdle: 20))
        XCTAssertEqual(store.downloads[1].stage, .running)
        replies[1](Event(prompt: "No peers"))
        XCTAssertEqual(store.running, [id])
        XCTAssertEqual(requests[2]["ticket"] as? String, "peer")
        XCTAssertEqual(requests[2]["job"] as? String, id.uuidString)
    }

    func testFullQueueYieldsOnlyAsManySlotsAsNeeded() async throws {
        let store = makeStore()
        store.options = settings(2)
        store.results = Event(ticket: "books")
        for name in ["A", "B", "C"] { store.choose(book(name)) }
        replies[0](Event(progress: "Waiting", peerIdle: 14))
        XCTAssertEqual(store.downloads[0].stage, .running)
        replies[1](Event(progress: "Waiting", peerIdle: 16))
        replies[0](Event(progress: "Waiting", peerIdle: 17))
        XCTAssertEqual(store.downloads.map(\.stage), [.running, .yielding, .queued])
        replies[1](Event(error: "Stopped"))
        XCTAssertEqual(store.downloads.map(\.stage), [.running, .queued, .running])
        store.stopAll()
        replies[2](Event(error: "Stopped"))
        replies[0](Event(error: "Stopped"))
        XCTAssertFalse(store.busy)
        XCTAssertEqual(requests.count, 3)
    }
}

final class MetadataTests: XCTestCase {
    func testPeerReportKeepsRetryAndSeparatesSourceChecks() {
        let message = "19.6% · No connected peers · retry in 23:21 · No alternate 08:46 · unavailable A, B"
        let row = TransferStatus(message, fraction: 0.196, failed: false)
        XCTAssertEqual(row.headline, "No connected peers")
        XCTAssertTrue(row.waiting)
        XCTAssertEqual(row.retry, "23:21")
        XCTAssertEqual(row.details, ["No alternative found at 08:46", "Unavailable providers\nA, B"])
        XCTAssertEqual(TransferStatus(message, fraction: nil, failed: true).headline, message)
        let active = "28.2% of 300 MB · 2 connected · 115 kB/s"
        XCTAssertEqual(TransferStatus(active, fraction: 0.282, failed: false).headline, active)
    }

    @MainActor func testInspectionRefreshesStaleRowsAndPersists() async throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let old = #"{"id":1,"title":"Book","author":"A","narrator":"","source":"Source","route":"Direct","detail":"Old","collection":false}"#
        let edition = try JSONDecoder().decode(Edition.self, from: Data(old.utf8))
        XCTAssertNil(edition.facts)
        let store = Store(directory: root)
        store.downloads = [Download(edition: edition, ticket: "a", force: false, stage: .completed,
                                    path: "/Book.m4b", warnings: ["No embedded chapters"])]
        XCTAssertEqual(store.downloads.first?.completedTitle, "Book")
        let info = Event(warnings: [], detail: "49 chapters", path: "/Book.m4b",
                         facts: ["Title": "Corrected Title", "Subtitle": "A Story", "Chapters": "49 chapters"])
        store.refreshCompleted(info)
        let updated = try XCTUnwrap(Store(directory: root).downloads.first)
        XCTAssertEqual(updated.completedTitle, "Corrected Title")
        XCTAssertEqual(updated.facts?["Subtitle"], "A Story")
        XCTAssertEqual(updated.facts?["Chapters"], "49 chapters")
        XCTAssertEqual(updated.warnings, [])
    }
}
