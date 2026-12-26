import XCTest
@testable import M4BFinder

@MainActor final class WishlistTests: XCTestCase {
    var requests = [[String: Any]]()
    var replies: [@MainActor (Event) -> Void] = []
    let wish = Wish(id: "1", title: "First", author: "Writer", cached: false, owned: false)
    let edition = Edition(id: 0, title: "First", author: "Writer", narrator: "", source: "Soulseek",
                          route: "Soulseek", detail: "", collection: false, completedBytes: 100, singleM4B: true)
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
        replies[0](Event(wishes: [wish], addedWishIDs: [wish.id]))
        XCTAssertEqual(store.tab, .wishlist)
        XCTAssertEqual(store.wishTitle, "")
        store.endpoints = [Endpoint(name: "Soulseek", state: "Reachable", detail: "", ms: 5, source: "soulseek")]
        store.find(wish)
        XCTAssertEqual(requests[1]["author"] as? String, "Writer")
        XCTAssertEqual(requests[1]["sources"] as? [String], ["soulseek"])
        replies[1](Event(recommendedID: 0, books: [edition], ticket: "old"))
        XCTAssertTrue(store.downloads.isEmpty)
        let other = Wish(id: "2", title: "Other", author: "Author", cached: false, owned: false)
        store.wishes = [other, wish]
        store.checkWishlist(only: [wish.id])
        XCTAssertEqual(requests[2]["wishID"] as? String, wish.id)
        replies[2](Event(books: [edition], ticket: "ambiguous"))
        XCTAssertTrue(store.downloads.isEmpty)
        store.checkWishlist(only: [wish.id])
        replies[3](Event(recommendedID: 0, books: [edition], ticket: "new"))
        XCTAssertEqual(store.tab, .search)
        XCTAssertEqual(store.results?.ticket, "old")
        XCTAssertEqual(requests[4]["ticket"] as? String, "new")
        store.wishlist("clear")
        replies[5](Event(wishes: []))
        XCTAssertTrue(store.wishes.isEmpty)
        XCTAssertEqual(store.downloads.count, 1)
    }

    func testUnknownAuthorBookmarkOpensTheFormWithoutAdding() async {
        let store = makeStore()
        let unknown = Edition(id: 0, title: "New", author: "Unknown author", narrator: "", source: "Shelf",
                              route: "Direct", detail: "", collection: false)
        store.wishlist("add", book: unknown)
        XCTAssertEqual(store.tab, .wishlist)
        XCTAssertEqual(store.wishTitle, "New")
        XCTAssertTrue(store.wishAuthor.isEmpty)
        XCTAssertTrue(requests.isEmpty)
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
        let data = Data(#"{"path":"/books/First.m4b","removedWishIDs":["1"],"verifiedBytes":5000000000}"#.utf8)
        replies[1](try JSONDecoder().decode(Event.self, from: data))
        XCTAssertEqual(store.wishes.map(\.id), [other.id])
        XCTAssertEqual(store.tab, .wishlist)
        XCTAssertEqual(store.downloads.first?.stage, .completed)
        store.refreshCompleted(Event(path: "/books/First.m4b", facts: ["Title": "First"]))
        let saved = try JSONEncoder().encode(store.downloads)
        XCTAssertEqual(try JSONDecoder().decode([Download].self, from: saved).first?.verifiedBytes, 5000000000)
    }

    func testRetryEvidenceSurvivesInspectAndOnlyItsVerifiedJobCanConsumeIt() async throws {
        let store = makeStore()
        store.wishes = [wish]
        store.enqueue(edition, ticket: "ticket")
        let path = "/books/First.m4b"
        let data = Data(#"{"path":"/books/First.m4b","verifiedBytes":0,"pendingRepairSHA256":"proof"}"#.utf8)
        replies[0](try JSONDecoder().decode(Event.self, from: data))
        let job = try JSONDecoder().decode([Download].self, from: JSONEncoder().encode(store.downloads))[0]
        XCTAssertEqual(job.pendingRepairSHA256, "proof")
        let facts = ["Title": "First"]
        store.refreshCompleted(Event(verifiedBytes: 0, path: path, facts: facts))
        let repaired = Event(removedWishIDs: ["1"], verifiedBytes: 512, path: path, facts: facts)
        store.refreshCompleted(repaired, repairID: UUID().uuidString)
        XCTAssertEqual(store.downloads[0].pendingRepairSHA256, "proof")
        XCTAssertEqual(store.downloads[0].verifiedBytes, 0)
        XCTAssertEqual(store.wishes.count, 1)
        store.run("repair", "Repairing…", ["path": path, "repairID": job.id.uuidString])
        replies[1](repaired)
        XCTAssertNil(store.downloads[0].pendingRepairSHA256)
        XCTAssertEqual(store.downloads[0].verifiedBytes, 512)
        XCTAssertTrue(store.wishes.isEmpty)
    }

    func testRefusedPeerWaitsForManualRetryAndBlocksDuplicateWish() async {
        let store = scheduledStore()
        store.enqueue(edition, ticket: "peer")
        replies[0](Event(error: "Peer refused this file.", networkStall: false))
        store.networkChanged()
        XCTAssertEqual(store.downloads.first?.stage, .failed)
        XCTAssertTrue(store.hasDownload(wish))
        XCTAssertEqual(requests.filter { $0["action"] as? String == "get" }.count, 1)
        store.resume(store.downloads[0].id)
        XCTAssertEqual(requests.last?["ticket"] as? String, "peer")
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

    func testQueuedRetryReusesTheJobAndReleasesItsSlot() async {
        let store = makeStore()
        var time = Date()
        store.now = { time }
        store.enqueue(edition, ticket: "tracks", force: true)
        let id = store.downloads[0].id
        replies[0](Event(error: "Peer timed out", networkStall: true))
        XCTAssertEqual(store.downloads[0].stage, .queued)
        XCTAssertTrue(store.running.isEmpty)
        time.addTimeInterval(299)
        await store.refreshBatch()
        XCTAssertEqual(requests.count, 1)
        store.offline = true
        time.addTimeInterval(1)
        await store.refreshBatch()
        XCTAssertEqual(requests.count, 1)
        store.offline = false
        await store.refreshBatch()
        await store.refreshBatch()
        XCTAssertEqual(requests.count, 2)
        XCTAssertEqual(requests.last?["job"] as? String, id.uuidString)
        XCTAssertEqual(requests.last?["ticket"] as? String, "tracks")
        XCTAssertEqual(requests.last?["force"] as? Bool, true)
        replies[1](Event(error: "Timeout", networkStall: true))
        store.retry(id)
        XCTAssertEqual(requests.count, 3)
        replies[2](Event(error: "Timeout", networkStall: true))
        store.pause(id)
        time.addTimeInterval(600)
        await store.refreshBatch()
        XCTAssertEqual(requests.count, 3)
        XCTAssertEqual(store.downloads[0].stage, .paused)
    }

    func testTimedRetrySkipsWishlistAndDisabledRetries() async {
        for automatic in [false, true] {
            let store = scheduledStore()
            store.options?.networkRetry = automatic
            store.enqueue(edition, ticket: "test", wishID: automatic ? wish.id : nil)
            replies.last?(Event(error: "Timeout", networkStall: true))
            XCTAssertEqual(store.downloads[0].stage, .failed)
            XCTAssertNil(store.downloads[0].retryAt)
        }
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

extension WishlistTests {
    private func scheduledStore(directory: URL? = nil) -> Store {
        let store = Store(directory: directory) { request, reply in
            self.requests.append(request)
            self.replies.append(reply)
            return Process()
        }
        store.options = Options(download: "/books", share: "/books", sharing: false, auto: true,
                                artwork: true, names: true, repair: true, expanded: false, hide: true)
        store.endpoints = [Endpoint(name: "Shelf", state: "Reachable", detail: "", ms: 5, source: "shelf"),
                           Endpoint(name: "Soulseek", state: "Reachable", detail: "", ms: 5, source: "soulseek")]
        store.enabled = true
        store.excludedSources = ["shelf"]
        return store
    }

    func testDefaultIntervalPersistsAcrossWakeAndSettingsChanges() async throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: folder) }
        let store = scheduledStore(directory: folder)
        var clock = Date(timeIntervalSince1970: 100)
        store.now = { clock }
        var options = try XCTUnwrap(store.options)
        XCTAssertEqual(options.checkHours, 12)
        XCTAssertFalse(options.checksWishlist)
        store.checkWishlistIfDue()
        XCTAssertTrue(requests.isEmpty)
        options.checksWishlist = true
        store.save(options)
        XCTAssertEqual(requests.first?["command"] as? String, "list")
        replies[0](Event(wishes: []))
        XCTAssertEqual(store.options?.wishlistNextCheck, 100 + 12 * 3600)
        clock.addTimeInterval(12 * 3600 - 1)
        store.checkWishlistIfDue()
        XCTAssertEqual(requests.count, 1)
        clock.addTimeInterval(1)
        store.offline = true
        store.checkWishlistIfDue()
        XCTAssertEqual(requests.count, 1)
        store.offline = false
        store.checkWishlistIfDue()
        store.checkWishlistIfDue()
        XCTAssertEqual(requests.count, 2)
        replies[1](Event(wishes: []))
        XCTAssertEqual(store.options?.wishlistNextCheck, 100 + 24 * 3600)
        options = try XCTUnwrap(store.options)
        options.checkHours = 3
        store.save(options)
        XCTAssertEqual(store.options?.wishlistNextCheck, clock.timeIntervalSince1970 + 3 * 3600)
        options.checksWishlist = false
        store.save(options)
        let file = folder.appendingPathComponent("settings.json")
        options = try JSONDecoder().decode(Options.self, from: Data(contentsOf: file))
        XCTAssertEqual(options.checkHours, 3)
        XCTAssertNil(options.wishlistNextCheck)
        options.checksWishlist = true
        store.save(options)
        replies[2](Event(wishes: []))
        let restored = scheduledStore(directory: folder)
        restored.options = try JSONDecoder().decode(Options.self, from: Data(contentsOf: file))
        XCTAssertEqual(restored.options?.wishlistNextCheck, clock.timeIntervalSince1970 + 3 * 3600)
        clock.addTimeInterval(50 * 3600)
        restored.now = { clock }
        restored.checkWishlistIfDue()
        replies[3](Event(wishes: []))
        restored.checkWishlistIfDue()
        XCTAssertEqual(requests.count, 4)
        XCTAssertEqual(restored.options?.wishlistNextCheck, clock.timeIntervalSince1970 + 3 * 3600)
    }

    func testAutoQueueNewWishesOnlyWithoutMovingFullDeadline() async throws {
        let store = scheduledStore()
        store.now = { Date(timeIntervalSince1970: 200) }
        store.options?.checksWishlist = true
        store.options?.wishlistNextCheck = 500
        let old = Wish(id: "old", title: "Older", author: "Writer", cached: false, owned: false)
        let next = Wish(id: "next", title: "Next", author: "Writer", cached: false, owned: false)
        let json = Data(#"{"addedWishIDs":["1"]}"#.utf8)
        var event = try JSONDecoder().decode(Event.self, from: json)
        event.wishes = [old, wish]
        store.wishlist("import", path: "first.csv")
        replies[0](event)
        XCTAssertEqual(requests.last?["wishID"] as? String, wish.id)
        store.wishlist("add")
        replies[2](Event(wishes: [old, wish, next], addedWishIDs: [next.id]))
        XCTAssertEqual(requests.count, 3)
        replies[1](Event(books: []))
        store.offline = true
        store.checkWishlistIfDue()
        XCTAssertEqual(requests.count, 3)
        store.offline = false
        store.checkWishlistIfDue()
        XCTAssertEqual(requests.last?["wishID"] as? String, next.id)
        replies[3](Event(books: []))
        store.wishlist("import", path: "first.csv")
        replies[4](Event(wishes: [wish, old, next], addedWishIDs: []))
        store.checkWishlistIfDue()
        XCTAssertEqual(requests.count, 5)
        XCTAssertEqual(store.options?.wishlistNextCheck, 500)
    }

    func testChangingHoursDuringFirstCheckKeepsItRunning() async throws {
        let store = scheduledStore()
        store.now = { Date(timeIntervalSince1970: 100) }
        var options = try XCTUnwrap(store.options)
        options.checksWishlist = true
        store.save(options)
        replies[0](Event(wishes: [wish]))
        XCTAssertEqual(requests.last?["wishID"] as? String, wish.id)
        options = try XCTUnwrap(store.options)
        options.checkHours = 4
        store.save(options)
        replies[1](Event(books: []))
        XCTAssertEqual(store.wishlistSummary, "Checked 1 · Queued 0")
        XCTAssertEqual(store.options?.wishlistNextCheck, 100 + 4 * 3600)
    }

    func testImportDuringFullReadIsNotLostOrSearchedTwice() async {
        let store = scheduledStore()
        store.options?.checksWishlist = true
        store.options?.wishlistNextCheck = 100
        store.checkWishlistIfDue()
        store.wishlist("import", path: "new.csv")
        let other = Wish(id: "2", title: "Other", author: "Writer", cached: false, owned: false)
        replies[1](Event(wishes: [wish, other], addedWishIDs: [wish.id, other.id]))
        replies[0](Event(wishes: [wish]))
        XCTAssertEqual(store.wishes.count, 2)
        XCTAssertEqual(requests.last?["wishID"] as? String, wish.id)
        replies[2](Event(books: []))
        store.checkWishlistIfDue()
        XCTAssertEqual(requests.last?["wishID"] as? String, other.id)
        replies[3](Event(books: []))
        store.checkWishlistIfDue()
        XCTAssertEqual(requests.count, 4)
    }

    func testScheduledCheckRecoversUnavailableProvidersWithoutRepeatedProbes() async throws {
        let store = scheduledStore()
        var clock = Date(timeIntervalSince1970: 100)
        store.now = { clock }
        store.options?.checksWishlist = true
        store.options?.wishlistNextCheck = 100
        let healthy = store.endpoints
        let metadata = Endpoint(name: "Metadata", state: "Reachable", detail: "", ms: 1)
        store.endpoints.append(metadata)
        store.markUnavailable(["soulseek": "Timed out", "shelf": "User excluded this source"])
        store.checkWishlistIfDue()
        XCTAssertEqual(requests.first?["action"] as? String, "network")
        XCTAssertEqual(requests.first?["searchOnly"] as? Bool, true)
        replies[0](Event(network: Array(store.endpoints.prefix(2))))
        store.checkWishlistIfDue()
        store.checkWishlistIfDue()
        XCTAssertEqual(requests.count, 1)
        clock.addTimeInterval(12 * 3600)
        store.checkWishlistIfDue()
        XCTAssertEqual(requests[1]["action"] as? String, "network")
        replies[1](Event(network: healthy))
        XCTAssertEqual(store.endpoints.last?.name, metadata.name)
        XCTAssertEqual(store.selectedSources, ["soulseek"])
        store.checkWishlistIfDue()
        replies[2](Event(wishes: [wish]))
        XCTAssertEqual(requests[3]["sources"] as? [String], ["soulseek"])
        replies[3](Event(books: []))
        XCTAssertEqual(store.wishlistSummary, "Checked 1 · Queued 0")
    }

    func testFailedDeadlineWriteDoesNotRepeatAnOverdueCheck() async throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: folder) }
        let store = scheduledStore(directory: folder)
        try Data().write(to: folder)  // A regular file blocks creation of the settings directory.
        store.options?.checksWishlist = true
        store.options?.wishlistNextCheck = 100
        store.checkWishlistIfDue()
        replies[0](Event(wishes: []))
        store.checkWishlistIfDue()
        XCTAssertEqual(requests.count, 1)
        XCTAssertEqual(store.options?.checksWishlist, false)
        XCTAssertNotNil(store.failure)
    }

    func testCheckUsesSeparateTicketsAndHonorsOtherJobsAndHistory() async throws {
        let store = scheduledStore()
        let waiting = Wish(id: "2", title: "Waiting", author: "Writer", cached: false, owned: false)
        let manual = Wish(id: "3", title: "Manual", author: "", cached: false, owned: false)
        let owned = Wish(id: "4", title: "Owned", author: "A", cached: false, owned: true)
        let done = Wish(id: "5", title: "Done", author: "A", cached: false, owned: false, completedAt: 100)
        let other = Wish(id: "6", title: "Last", author: "A", cached: false, owned: false)
        let batch = Wish(id: "7", title: "Earlier", author: "A", cached: false, owned: false)
        store.batch = Batch(updated: Date().timeIntervalSince1970, running: true, items: [
            Batch.Item(title: batch.title, status: "Paused", fraction: 0, stage: "paused")])
        let paused = Edition(id: 0, title: "WAITING", author: "Writer", narrator: "", source: "Shelf",
                             route: "Direct", detail: "", collection: false, workID: "2")
        store.downloads = [Download(edition: paused, ticket: "paused", force: false, stage: .paused)]
        store.query = "My own search"
        store.checkWishlist()
        store.checkWishlist()
        XCTAssertEqual(requests.count, 1)
        replies[0](Event(wishes: [waiting, owned, manual, batch, wish, other], completedWishes: [done]))
        XCTAssertEqual(requests[1]["query"] as? String, wish.title)
        XCTAssertEqual(requests[1]["sources"] as? [String], ["soulseek"])
        XCTAssertEqual(requests[1]["literal"] as? Bool, true)
        XCTAssertNil(requests[1]["page"])
        store.search()
        XCTAssertTrue(store.foregroundBusy)
        replies[2](Event(books: [], ticket: "foreground"))
        replies[1](Event(recommendedID: 0, books: [edition], ticket: "wishlist"))
        XCTAssertEqual(requests[3]["ticket"] as? String, "wishlist")
        XCTAssertEqual(requests[3]["wishID"] as? String, wish.id)
        XCTAssertEqual(requests[4]["query"] as? String, other.title)
        replies[4](Event(books: [], ticket: "no-match"))
        XCTAssertEqual(store.results?.ticket, "foreground")
        XCTAssertEqual(store.tab, .search)
        XCTAssertEqual(store.query, "My own search")
        XCTAssertEqual(store.wishlistSummary, "Checked 2 · Queued 1")
        XCTAssertEqual(store.downloads.first?.stage, .paused)
        XCTAssertEqual(store.completedWishes.first?.id, done.id)
        replies[3](Event(prompt: "No peers"))
        XCTAssertNil(store.confirm)
        XCTAssertEqual(store.downloads.last?.stage, .waiting)
        store.checkWishlist()
        replies[5](Event(wishes: [wish]))
        XCTAssertEqual(requests.count, 6)
        XCTAssertEqual(store.downloads.count, 2)
    }

    func testStoppedChangedAndRemovedWishesDiscardLateSelections() async throws {
        for reason in ["stop", "disable", "source", "removed", "otherJob", "quit"] {
            requests = []
            replies = []
            let store = scheduledStore()
            store.options?.checksWishlist = true
            store.checkWishlist()
            replies[0](Event(wishes: [wish]))
            switch reason {
            case "stop": store.cancelWishlistCheck()
            case "disable":
                var options = try XCTUnwrap(store.options)
                options.checksWishlist = false
                store.save(options)
            case "source": store.excludedSources.insert("soulseek")
            case "removed": store.wishlist("remove", id: wish.id)
            case "otherJob":
                store.downloads = [Download(edition: edition, ticket: "user", force: false, stage: .failed)]
            default: store.stopAll()
            }
            replies[1](Event(recommendedID: 0, books: [edition], ticket: "late"))
            XCTAssertFalse(store.downloads.contains { $0.ticket == "late" }, reason)
            XCTAssertNil(store.wishlistCheck, reason)
        }
    }

    func testIndependentClearAndQueueRestoration() async throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: folder) }
        let store = scheduledStore(directory: folder)
        store.checkWishlist()
        replies[0](Event(wishes: [wish]))
        replies[1](Event(recommendedID: 0, books: [edition], ticket: "auto"))
        let restored = scheduledStore(directory: folder)
        let job = try XCTUnwrap(restored.downloads.first)
        XCTAssertEqual(job.stage, .paused)
        XCTAssertEqual(job.wishID, wish.id)
        restored.resume(job.id)
        XCTAssertEqual(requests.last?["wishID"] as? String, wish.id)
        replies.last?(Event(removedWishIDs: [wish.id], path: "/books/First.m4b"))
        let data = Data(#"{"wishes":[],"completedWishes":[{"id":"1","title":"First","author":"Writer","cached":false,"owned":false,"completedAt":123}]}"#.utf8)
        let history = try JSONDecoder().decode(Event.self, from: data)
        restored.wishlist()
        replies.last?(history)
        XCTAssertEqual(restored.completedWishes.first?.completedAt, 123)
        restored.wishlist("clearCompleted")
        XCTAssertEqual(requests.last?["command"] as? String, "clearCompleted")
        replies.last?(Event(wishes: [], completedWishes: []))
        XCTAssertTrue(restored.completedWishes.isEmpty)
        XCTAssertEqual(restored.downloads.first?.stage, .completed)
        restored.wishlist()
        replies.last?(history)
        restored.clearCompleted()
        XCTAssertTrue(restored.downloads.isEmpty)
        XCTAssertEqual(restored.completedWishes.map(\.id), [wish.id])
    }
}
