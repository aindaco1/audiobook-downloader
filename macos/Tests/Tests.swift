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
