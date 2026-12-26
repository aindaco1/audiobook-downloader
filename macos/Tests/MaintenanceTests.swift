import XCTest
@testable import M4BFinder

@MainActor final class MaintenanceTests: XCTestCase {
    let edition = Edition(id: 1, title: "Old", author: "Someone", narrator: "",
                          source: "Shelf", route: "Direct", detail: "", collection: false)
    var replies = [@MainActor (Event) -> Void]()

    func testAutomaticSyncIsOptInAndRetriesOnlyPendingBooksWhileIdle() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        var actions = [String]()
        let store = Store(directory: dir) { request, reply in
            actions.append(request["action"] as? String ?? "")
            self.replies.append(reply)
            return Process()
        }
        var now = Date()
        store.now = { now }
        let pending = dir.appendingPathComponent("Shelf Sync")
        try FileManager.default.createDirectory(at: pending, withIntermediateDirectories: true)
        try Data().write(to: pending.appendingPathComponent("one.json"))
        store.run("settings", "Load")
        replies[0](Event(shelfConnected: true))
        store.syncShelfIfDue()
        XCTAssertEqual(actions, ["settings"])
        store.run("maintenance", "Enable", ["command": "automatic", "automatic": true])
        replies[1](Event(audit: [], shelfConnected: true, shelfAutomatic: true))
        store.offline = true
        store.syncShelfIfDue()
        XCTAssertEqual(actions.count, 2)
        store.offline = false
        store.syncShelfIfDue()
        XCTAssertEqual(actions.last, "shelf-sync")
        store.run("maintenance", "Scan", ["command": "scan"])
        XCTAssertNil(store.maintenance)
        replies[2](Event(shelfSummary: "1 waiting"))
        XCTAssertEqual(store.shelfSummary, "1 waiting")
        store.syncShelfIfDue()
        XCTAssertEqual(actions.count, 3)
        now.addTimeInterval(61)
        store.syncShelfIfDue()
        XCTAssertEqual(actions.count, 4)
        replies[3](Event(shelfSummary: "1 in sync"))
        try FileManager.default.removeItem(at: pending)
        now.addTimeInterval(61)
        store.syncShelfIfDue()
        XCTAssertEqual(actions.count, 4)
    }

    func testSelectedRepairRefreshesFactsWithoutTransferEvidence() async throws {
        let store = Store { _, reply in
            self.replies.append(reply)
            return Process()
        }
        store.downloads = [Download(edition: edition, ticket: "t", force: false, verifiedBytes: 42,
                                    stage: .completed, path: "/test/fixture.m4b")]
        let json = #"""
        {"audit":[{"id":"one","title":"Orbit","issues":["Metadata"],"review":false,"repairable":true},
                  {"id":"two","title":"Other","issues":[],"review":false,"repairable":false,"syncToken":"abc"}],
         "auditSummary":"2 to check","shelfConnected":true}
        """#
        store.run("maintenance", "Scan", ["command": "scan"])
        XCTAssertEqual(store.maintenance, "scan")
        replies[0](try JSONDecoder().decode(Event.self, from: Data(json.utf8)))
        XCTAssertEqual(store.audit.count, 2)
        XCTAssertTrue(store.shelfConnected)
        store.run("maintenance", "Repair", ["command": "repair", "selected": ["one": ""]])
        let moved = #"{"verifiedBytes":0,"previousPath":"/test/fixture.m4b","path":"/test/Orbit.m4b","facts":{"Title":"Orbit"}}"#
        let updated = try JSONDecoder().decode(Event.self, from: Data(moved.utf8))
        replies[1](Event(audit: [], refreshed: [updated]))
        XCTAssertEqual(store.audit.map(\.id), ["two"])
        XCTAssertEqual(store.audit.first?.syncToken, "abc")
        XCTAssertEqual(store.downloads.first?.completedTitle, "Orbit")
        XCTAssertEqual(store.downloads.first?.path, "/test/Orbit.m4b")
        XCTAssertEqual(store.downloads.first?.verifiedBytes, 42)
        XCTAssertNil(store.maintenance)
    }

    func testMaintenanceAndTransfersDoNotOverlapEvenAfterAnError() async {
        let store = Store { _, reply in
            self.replies.append(reply)
            return Process()
        }
        store.run("maintenance", "Scan", ["command": "scan"])
        store.downloads = [Download(edition: edition, ticket: "t", force: false)]
        store.pump()
        XCTAssertFalse(store.transferring)
        replies[0](Event(error: "Check the library"))
        XCTAssertEqual(store.auditSummary, "Check the library")
        XCTAssertTrue(store.transferring)
        store.run("maintenance", "Repair", ["command": "repair"])
        XCTAssertNil(store.maintenance)
        XCTAssertEqual(replies.count, 2)
    }
}
