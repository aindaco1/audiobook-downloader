import XCTest
@testable import M4BFinder

@MainActor final class MaintenanceTests: XCTestCase {
    let edition = Edition(id: 1, title: "Old", author: "Someone", narrator: "",
                          source: "Shelf", route: "Direct", detail: "", collection: false)
    var replies = [@MainActor (Event) -> Void]()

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
        let updated = Event(verifiedBytes: 0, path: "/test/fixture.m4b", facts: ["Title": "Orbit"])
        replies[1](Event(audit: [], refreshed: [updated]))
        XCTAssertEqual(store.audit.map(\.id), ["two"])
        XCTAssertEqual(store.audit.first?.syncToken, "abc")
        XCTAssertEqual(store.downloads.first?.completedTitle, "Orbit")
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
