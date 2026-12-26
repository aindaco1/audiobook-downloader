import SwiftUI
import XCTest
@testable import M4BFinder

@MainActor final class TabScrollTests: XCTestCase {
    func testIndependentPositionsAndNewSearch() async throws {
        _ = NSApplication.shared
        let wishes = (0..<75).map {
            Wish(id: String($0), title: "Wish \($0)", author: "Author", cached: false, owned: false)
        }
        var refresh: (@MainActor (Event) -> Void)?
        var delay = false
        let store = Store { _, reply in
            if delay { refresh = reply } else { reply(Event(wishes: wishes)) }
            return Process()
        }
        store.checked = Date()
        let books = (0..<120).map {
            Edition(id: $0, title: "Edition \($0)", author: "Author", narrator: "",
                    source: "Shelf", route: "Direct", detail: "English", collection: false)
        }
        store.results = Event(books: books, ticket: "first")
        store.downloads = books.prefix(25).map { Download(edition: $0, ticket: "first", force: false) }
        let host = NSHostingView(rootView: MainWindow(store: store, updater: AppUpdateController()))
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 880, height: 640),
                              styleMask: .borderless, backing: .buffered, defer: false)
        window.contentView = host
        defer { window.contentView = nil }

        func scrollViews(_ view: NSView) -> [NSScrollView] {
            if let scroll = view as? NSScrollView, scroll.contentView.documentRect.height > scroll.contentSize.height {
                return [scroll]
            }
            return view.subviews.flatMap { scrollViews($0) }
        }

        func select(_ tab: Store.Tab) async {
            store.tab = tab
            await Task.yield()
            host.layoutSubtreeIfNeeded()
        }

        func otherPage(than others: NSScrollView...) throws -> NSScrollView {
            let views = scrollViews(host).filter { view in !others.contains { $0 === view } }
            XCTAssertEqual(views.count, 1)
            return try XCTUnwrap(views.first)
        }

        await select(.search)
        // Before the first Wishlist visit, only Search and Downloads have rows.
        let search = try XCTUnwrap(scrollViews(host).max {
            $0.contentView.documentRect.height < $1.contentView.documentRect.height
        })
        search.contentView.scroll(to: NSPoint(x: 0, y: 1600))
        await select(.downloads)
        let downloads = try otherPage(than: search)
        downloads.contentView.scroll(to: NSPoint(x: 0, y: 530))
        await select(.wishlist)
        let wishlist = try otherPage(than: search, downloads)
        wishlist.contentView.scroll(to: NSPoint(x: 0, y: 820))
        await select(.wishlist)
        store.downloads[0].fraction = 0.5
        await select(.network)
        await select(.search)
        XCTAssertEqual(try otherPage(than: downloads, wishlist).documentVisibleRect.minY, 1600, accuracy: 1)
        store.results = Event(books: books, ticket: "second")
        await select(.search)
        let fresh = try otherPage(than: downloads, wishlist)
        XCTAssertEqual(fresh.documentVisibleRect.minY, 0, accuracy: 1)
        await select(.downloads)
        XCTAssertEqual(try otherPage(than: fresh, wishlist).documentVisibleRect.minY, 530, accuracy: 1)
        delay = true
        await select(.wishlist)
        // The progress bar changes the layout during a slow library lookup.
        // Simulate a focus reset before the refreshed rows arrive.
        let finish = try XCTUnwrap(refresh)
        wishlist.contentView.scroll(to: .zero)
        await select(.wishlist)
        finish(Event(wishes: wishes))
        await select(.wishlist)
        await select(.wishlist)
        XCTAssertEqual(try otherPage(than: fresh, downloads).documentVisibleRect.minY, 820, accuracy: 1)
    }
}
