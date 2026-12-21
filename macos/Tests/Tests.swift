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
