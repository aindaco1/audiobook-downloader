import XCTest
@testable import M4BFinder

@MainActor final class WishlistTests: XCTestCase {
    var requests = [[String: Any]]()
    var replies: [@MainActor (Event) -> Void] = []
    let wish = Wish(id: "1", title: "First", author: "Writer", cached: false, owned: false)
    let edition = Edition(id: 0, title: "First", author: "Writer", narrator: "", source: "Soulseek",
                          route: "Soulseek", detail: "", collection: false)
    func makeStore() -> Store {
        let store = Store { request, reply in
            self.requests.append(request)
            self.replies.append(reply)
            return Process()
        }
        store.enabled = true
        return store
    }

    func testAccountStatusIsIndependentOfSearchAndQueue() async throws {
        let store = makeStore()
        store.run("find", "Searching")
        store.run("account", "Checking", ["command": "status"])
        XCTAssertEqual(requests[1]["action"] as? String, "account")
        XCTAssertNil(requests[1]["password"])
        XCTAssertTrue(store.foregroundBusy)
        let reply = Data(#"{"account":{"scope":"Mac app","username":"reader","enabled":false,"sharing":true,"session":"Idle","eligible":2,"note":""}}"#.utf8)
        replies[1](try JSONDecoder().decode(Event.self, from: reply))
        XCTAssertEqual(store.account?.eligible, 2)
        XCTAssertFalse(store.enabled)
        XCTAssertNotNil(store.accountChecked)
        store.run("account", "Testing", ["command": "test"])
        replies[2](Event(error: "Timeout"))
        XCTAssertEqual(store.accountError, "Timeout")
        XCTAssertEqual(store.account?.username, "reader")
        XCTAssertTrue(store.foregroundBusy)
        XCTAssertNil(store.failure)
        replies[0](Event(books: []))
        XCTAssertFalse(store.busy)
    }

    func testSaveAndFindQueuesOnlyByExplicitRequest() async throws {
        let store = makeStore()
        store.wishTitle = wish.title
        store.wishAuthor = wish.author
        store.wishlist("add")
        XCTAssertEqual(requests[0]["title"] as? String, wish.title)
        replies[0](Event(wishes: [wish]))
        XCTAssertEqual(store.tab, .wishlist)
        XCTAssertEqual(store.wishTitle, "")
        store.endpoints = [Endpoint(name: "Soulseek", state: "Reachable", detail: "", ms: 5, source: "soulseek")]
        store.find(wish)
        XCTAssertEqual(requests[1]["author"] as? String, "Writer")
        XCTAssertEqual(requests[1]["sources"] as? [String], ["soulseek"])
        replies[1](Event(recommendedID: 0, books: [edition], ticket: "old"))
        XCTAssertTrue(store.downloads.isEmpty)
        store.find(wish, queue: true)
        XCTAssertEqual(requests[2]["sources"] as? [String], ["soulseek"])
        replies[2](Event(books: [edition], ticket: "ambiguous"))
        XCTAssertTrue(store.downloads.isEmpty)
        store.find(wish, queue: true)
        replies[3](Event(recommendedID: 0, books: [edition], ticket: "new"))
        XCTAssertEqual(store.tab, .downloads)
        XCTAssertEqual(requests[4]["ticket"] as? String, "new")
        store.wishlist("clear")
        replies[5](Event(wishes: []))
        XCTAssertTrue(store.wishes.isEmpty)
        XCTAssertEqual(store.downloads.count, 1)
    }

    func testRouteSwitchAndReconnectAreDistinctFromInitialAndDuplicateSignals() async {
        let network = NetworkChanges()
        XCTAssertFalse(network.changed(to: nil))
        XCTAssertFalse(network.changed(to: "wifi-1"))
        XCTAssertFalse(network.changed(to: "wifi-1"))
        XCTAssertTrue(network.changed(to: "wifi-2"))
        XCTAssertFalse(network.changed(to: nil))
        XCTAssertTrue(network.changed(to: "wifi-2"))
        XCTAssertFalse(network.changed(to: "wifi-2"))
    }

    func testVerifiedDownloadRemovesOnlyConfirmedWishlistIDs() async throws {
        let store = makeStore()
        let other = Wish(id: "2", title: wish.title, author: "Other", cached: false, owned: false)
        store.wishes = [wish, other]
        store.enqueue(edition, ticket: "ticket")
        store.tab = .wishlist
        replies[0](Event(error: "Stalled", networkStall: true))
        XCTAssertEqual(store.wishes.count, 2)
        store.resume(store.downloads[0].id)
        let data = Data(#"{"path":"/books/First.m4b","removedWishIDs":["1"]}"#.utf8)
        replies[1](try JSONDecoder().decode(Event.self, from: data))
        XCTAssertEqual(store.wishes.map(\.id), [other.id])
        XCTAssertEqual(store.tab, .wishlist)
        XCTAssertEqual(store.downloads.first?.stage, .completed)
    }

    func testRetryReusesJobAndHonorsPauseRemoveAndSettings() async {
        let store = makeStore()
        store.enqueue(edition, ticket: "peer")
        let id = store.downloads[0].id
        replies[0](Event(error: "Stalled", networkStall: true))
        store.enabled = false
        store.networkChanged()
        XCTAssertEqual(requests.count, 1)
        store.enabled = true
        store.options = Options(download: "/a", share: "/b", sharing: false, auto: true,
                                artwork: true, names: true, repair: true, expanded: false, hide: true)
        store.options?.networkRetry = false
        store.networkChanged()
        XCTAssertEqual(requests.count, 1)
        store.options?.networkRetry = true
        store.networkChanged()
        XCTAssertEqual(requests[1]["job"] as? String, id.uuidString)
        XCTAssertEqual(requests[1]["ticket"] as? String, "peer")
        replies[1](Event(error: "Stalled", networkStall: true))
        XCTAssertEqual(requests.count, 2)
        store.pause(id)
        store.networkChanged()
        XCTAssertEqual(store.downloads.first?.stage, .paused)
        store.remove(id)
        store.networkChanged()
        XCTAssertEqual(requests.count, 2)
        XCTAssertTrue(store.downloads.isEmpty)
    }

    func testStallAfterSwitchRetriesOnceAndPermanentFailureNeverRetries() async {
        let store = makeStore()
        store.enqueue(edition, ticket: "peer")
        replies[0](Event(progress: "Receiving", peerIdle: 0))
        store.networkChanged()
        XCTAssertEqual(requests.count, 1)
        XCTAssertEqual(store.downloads.first?.stage, .running)
        replies[0](Event(error: "Stalled", networkStall: true))
        XCTAssertEqual(requests.count, 2)
        replies[1](Event(error: "Login rejected"))
        store.networkChanged()
        XCTAssertEqual(requests.count, 2)
        XCTAssertEqual(store.downloads.first?.stage, .failed)
    }

    func testIdlePeerIsReleasedBeforeRetrying() async {
        let store = makeStore()
        store.enqueue(edition, ticket: "peer")
        replies[0](Event(progress: "Waiting", peerIdle: 35))
        store.networkChanged()
        XCTAssertEqual(store.downloads.first?.stage, .yielding)
        XCTAssertEqual(requests.count, 1)
        replies[0](Event(error: "Cancelled"))
        XCTAssertEqual(requests.count, 2)
        replies[1](Event(path: "/books/first.m4b"))
        store.networkChanged()
        XCTAssertEqual(requests.count, 2)
    }
}
