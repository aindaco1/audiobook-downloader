import SwiftUI
import XCTest
@testable import M4BFinder

@MainActor final class TabScrollTests: XCTestCase {
    func testIndependentPositionsAndNewSearch() async throws {
        _ = NSApplication.shared
        let store = Store { _, reply in
            reply(Event(wishes: []))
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

        func page(_ tab: Store.Tab) async throws -> NSScrollView {
            await select(tab)
            // The search fixture is much longer than the downloads list.
            let views = scrollViews(host).sorted { $0.contentView.documentRect.height < $1.contentView.documentRect.height }
            XCTAssertEqual(views.count, 2)
            return try XCTUnwrap(tab == .search ? views.last : views.first)
        }

        let search = try await page(.search)
        search.contentView.scroll(to: NSPoint(x: 0, y: 1600))
        let downloads = try await page(.downloads)
        downloads.contentView.scroll(to: NSPoint(x: 0, y: 530))
        await select(.wishlist)
        store.downloads[0].fraction = 0.5
        await select(.network)
        let returned = try await page(.search)
        XCTAssertEqual(returned.documentVisibleRect.minY, 1600, accuracy: 1)
        let resumed = try await page(.downloads)
        XCTAssertEqual(resumed.documentVisibleRect.minY, 530, accuracy: 1)
        await select(.search)
        store.results = Event(books: books, ticket: "second")
        let fresh = try await page(.search)
        XCTAssertEqual(fresh.documentVisibleRect.minY, 0, accuracy: 1)
        let unchanged = try await page(.downloads)
        XCTAssertEqual(unchanged.documentVisibleRect.minY, 530, accuracy: 1)
    }
}
