import Foundation

extension Options {
    var wishlistInterval: TimeInterval { Double(checkHours) * 3600 }

    mutating func scheduleWishlist(from date: Date) {
        wishlistNextCheck = checksWishlist ? date.timeIntervalSince1970 + wishlistInterval : nil
    }
}

extension Store {
    struct WishlistCheck {
        var remaining = ArraySlice<Wish>()
        var searched = 0
        var queued = 0
        var errors = 0
    }

    func hasDownload(_ wish: Wish) -> Bool {
        batchItems.contains { $0.title == wish.title && $0.stage != "completed" } ||
            existing(title: wish.title, author: wish.author, workID: wish.id) != nil
    }

    func markUnavailable(_ unavailable: [String: String]?) {
        guard let unavailable, !unavailable.isEmpty else { return }
        endpoints = endpoints.map { row in
            guard let source = row.source, let reason = unavailable[source] else { return row }
            return Endpoint(name: row.name, state: "Unavailable", detail: reason, ms: 0, source: source)
        }
    }

    func searchWish(_ wish: Wish, queue: Bool, background: Bool = false) {
        var args: [String: Any] = ["query": wish.title, "author": wish.author, "field": "title",
                                   "sources": selectedSources, "expanded": expanded, "literal": true, "queue": queue]
        if queue { args["wishID"] = wish.id }
        run("find", queue ? "Checking " + wish.title : "Searching…", args, checkingWishes: background)
    }

    @discardableResult
    func queueRecommendation(_ event: Event, args: [String: Any], background: Bool) -> Bool {
        guard !quitting, args["queue"] as? Bool == true, let id = args["wishID"] as? String,
              let wish = wishes.first(where: { $0.id == id }), !wish.owned, !hasDownload(wish),
              let sources = args["sources"] as? [String], sources == selectedSources, !sources.isEmpty,
              let ticket = event.ticket, let selected = event.recommendedID,
              let book = event.books?.first(where: { $0.id == selected }),
              book.singleM4B == true, (book.completedBytes ?? 0) > 0, !book.collection,
              ["P2P", "Direct", "Soulseek", "Resume"].contains(book.route) else { return false }
        return enqueue(book, ticket: ticket, wishID: id, background: background)
    }

    // The window's existing refresh task runs on every tab and after wake.
    func checkWishlistIfDue() {
        guard !quitting, let options, options.checksWishlist, wishlistCheck == nil else { return }
        guard let due = options.wishlistNextCheck else { save(options); return }
        let date = now()
        guard due <= date.timeIntervalSince1970, !checkingNetwork, !offline, !foregroundBusy else { return }
        // Recheck failed providers once per interval, even if every search source went down.
        if date >= (wishlistNetworkRetry ?? .distantPast), endpoints.contains(where: {
            guard let source = $0.source else { return false }
            return enabledSource($0) && !excludedSources.contains(source) && !$0.reachable
        }) {
            wishlistNetworkRetry = date.addingTimeInterval(options.wishlistInterval)
            run("network", "Checking providers…", ["searchOnly": true, "wishlistRefresh": true])
            return
        }
        checkWishlist()
    }

    func checkWishlist() {
        guard !quitting, wishlistCheck == nil, activities[.wishlistCheck] == nil,
              !foregroundBusy, !selectedSources.isEmpty else { return }
        wishlistCheck = WishlistCheck()
        run("wishlist", "Reading wishlist…", ["command": "list"], checkingWishes: true)
    }

    func continueWishlistCheck(_ event: Event, args: [String: Any]) {
        guard var pass = wishlistCheck, !quitting else { return }
        if args["command"] != nil {
            guard let rows = event.wishes else {
                endWishlistCheck(event.error ?? "Could not read the wishlist.")
                return
            }
            wishes = rows
            completedWishes = event.completedWishes ?? []
            pass.remaining = rows[...]
        } else {
            if event.error != nil || !(event.unavailable ?? [:]).isEmpty { pass.errors += 1 }
            if event.error == nil && queueRecommendation(event, args: args, background: true) { pass.queued += 1 }
            markUnavailable(event.unavailable)
        }
        while let wish = pass.remaining.popFirst() {
            guard !wish.owned, !wish.author.isEmpty, !hasDownload(wish),
                  wishes.contains(where: { $0.id == wish.id }) else { continue }
            if selectedSources.isEmpty {
                endWishlistCheck("No available networks. Queued \(pass.queued) before stopping.", reschedule: !offline)
                return
            }
            pass.searched += 1
            wishlistCheck = pass
            searchWish(wish, queue: true, background: true)
            return
        }
        let errors = pass.errors == 0 ? "" : " · \(pass.errors) with errors"
        endWishlistCheck("Checked \(pass.searched) · Queued \(pass.queued)" + errors)
    }

    func cancelWishlistCheck(reschedule: Bool = true) {
        guard wishlistCheck != nil else { return }
        stop(.wishlistCheck)
        endWishlistCheck("Check stopped", reschedule: reschedule)
    }

    func endWishlistCheck(_ message: String, reschedule: Bool = true) {
        wishlistCheck = nil
        wishlistSummary = message
        if reschedule, var options, options.checksWishlist, !quitting {
            options.scheduleWishlist(from: now())
            save(options)
        }
    }
}
