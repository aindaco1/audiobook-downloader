import XCTest
@testable import M4BFinder

final class Tests: XCTestCase {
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

    func testSharedPreferences() throws {
        let data = Data(#"{"download":"/a","share":"/b","sharing":false,"repair":true,"auto":true,"expanded":false,"names":true,"artwork":true,"hide":true}"#.utf8)
        let options = try JSONDecoder().decode(Options.self, from: data)
        XCTAssertNotEqual(options.download, options.share)
        XCTAssertEqual(try JSONDecoder().decode(Options.self, from: JSONEncoder().encode(options)), options)
    }
}

@MainActor final class ConcurrentSearchTests: XCTestCase {
    let edition = Edition(id: 0, title: "First", author: "Someone", narrator: "",
                          source: "Soulseek", route: "Soulseek", detail: "", collection: false)
    var requests: [[String: Any]] = []
    var replies: [@MainActor (Event) -> Void] = []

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
        store.search()
        XCTAssertTrue(store.foregroundBusy)
        XCTAssertEqual(requests[1]["query"] as? String, "Second")
        replies[1](Event(books: [], ticket: "new"))
        XCTAssertTrue(store.busy)
        XCTAssertFalse(store.foregroundBusy)
        XCTAssertEqual(store.activities[.transfer]?.fraction, 0.12)
        replies[0](Event(prompt: "Try anyway?"))
        let confirmation = try XCTUnwrap(store.confirm)
        store.accept(confirmation)
        XCTAssertEqual(requests[2]["ticket"] as? String, "original")
        XCTAssertEqual(store.results?.ticket, "new")
        replies[2](Event(message: "Complete"))
        XCTAssertFalse(store.busy)
    }

    func testStoppingEitherOperationLeavesOtherRunning() async throws {
        for stopped in Store.Operation.allCases {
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
            store.search()
            XCTAssertEqual(children.count, 2)
            store.stop(stopped)
            let index = stopped == .transfer ? 0 : 1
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
    func testPauseResumeAndRemoveWithOtherBookQueued() async throws {
        let store = makeStore()
        store.results = Event(ticket: "first")
        store.choose(book("A"))
        XCTAssertEqual(store.tab, .downloads)
        let first = try XCTUnwrap(store.current)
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
        XCTAssertEqual(store.current, second)
        XCTAssertEqual(requests[1]["ticket"] as? String, "second")
        store.resume(first)
        store.remove(second)
        XCTAssertEqual(store.downloads[1].stage, .removing)
        replies[1](Event(error: "Stopped"))
        XCTAssertEqual(store.downloads.count, 1)
        XCTAssertEqual(store.current, first)
        XCTAssertEqual(requests[2]["ticket"] as? String, "first")
        XCTAssertEqual(requests[2]["job"] as? String, first.uuidString)
        replies[2](Event(error: "Failed"))
        XCTAssertNil(store.current)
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
        store.results = Event(ticket: "old")
        store.choose(book("A"))
        store.choose(book("B"))
        store.choose(book("C"))
        let current = try XCTUnwrap(store.current)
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
}
