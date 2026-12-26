import SwiftUI
import UniformTypeIdentifiers

// A slow list refresh can change the viewport twice as the progress bar comes
// and goes. Keep the last visible offset until the list is ready again.
struct WishlistScroll: ViewModifier {
    let ready: Bool
    @State private var position = ScrollPosition()
    @State private var offset: CGFloat = 0

    func body(content: Content) -> some View {
        content.scrollPosition($position)
            .onScrollGeometryChange(for: CGFloat.self) { $0.contentOffset.y } action: { _, y in
                if ready { offset = max(0, y) }
            }
            .onChange(of: ready) { _, ready in
                if ready && offset > 0 { position.scrollTo(y: offset) }
            }
    }
}

struct WishlistView: View {
    @ObservedObject var store: Store
    @State private var clearing = false
    @State private var clearingCompleted = false
    @State private var needsAuthor: Wish?
    @State private var author = ""
    @FocusState private var focusTitle: Bool

    var body: some View {
        SectionCard(title: "Wishlist", systemImage: "bookmark") {
            HStack {
                TextField("Book title", text: $store.wishTitle).focused($focusTitle)
                TextField("Author", text: $store.wishAuthor)
                Button("Add") { add() }.buttonStyle(.borderedProminent).disabled(empty)
            }
            .textFieldStyle(.roundedBorder).controlSize(.large).onSubmit { add() }
            .disabled(store.foregroundBusy)
            HStack {
                Button("Import CSV…") { csv("import") }
                Button("Save CSV template…") { csv("template") }
                Button("Export active…") { csv("export") }.disabled(store.wishes.isEmpty)
                Text("Title and author required").font(.callout).foregroundStyle(.secondary)
            }.disabled(store.foregroundBusy)
            Divider()
            if let options = store.options {
                let model = Binding(get: { store.options ?? options }, set: { store.save($0) })
                HStack {
                    Toggle("Auto-queue every", isOn: model.checksWishlist)
                    TextField("Hours", value: model.checkHours, format: .number.grouping(.never))
                        .frame(width: 54).textFieldStyle(.roundedBorder).accessibilityLabel("Check interval in hours")
                    Text(options.checkHours == 1 ? "hour" : "hours")
                    Spacer()
                    if store.wishlistCheck != nil {
                        Button("Stop check") { store.cancelWishlistCheck() }
                    } else {
                        Button("Check now") { store.checkWishlist() }
                            .buttonStyle(.borderedProminent)
                            .disabled(!canCheck || store.wishes.isEmpty)
                    }
                }
                VStack(alignment: .leading, spacing: 4) {
                    Text("Each check can download one matching M4B per wish. Auto-queue starts when enabled and searches new books as you add or import them. Keep the app open.")
                        .fixedSize(horizontal: false, vertical: true)
                    if let activity = store.activities[.wishlistCheck] {
                        Text(activity.title).lineLimit(1)
                    } else {
                        if let due = options.wishlistNextCheck, options.checksWishlist {
                            Text("Next check · " + Date(timeIntervalSince1970: due).formatted(date: .abbreviated, time: .shortened))
                        }
                        if let summary = store.wishlistSummary { Text(summary) }
                    }
                    if store.selectedSources.isEmpty {
                        Text(store.checkingNetwork ? "Checking networks…" : "Choose an available network in Search to find editions.")
                    }
                }.font(.callout).foregroundStyle(.secondary)
            }
        }
        SectionCard(title: "Active (\(store.wishes.count))", systemImage: "bookmark.fill") {
            if store.wishes.isEmpty {
                Text("Add a title and author, import a CSV or bookmark an edition in Search.").foregroundStyle(.secondary)
            } else {
                HStack {
                    Text("Find editions to choose a recording yourself.").font(.callout).foregroundStyle(.secondary)
                    Spacer()
                    Button("Clear Active…") { clearing = true }
                }
                LazyVStack(spacing: 12) {
                    ForEach(store.wishes) { wish in
                        let hasDownload = store.hasDownload(wish)
                        Divider()
                        HStack(spacing: 12) {
                            label(wish)
                            Spacer()
                            if wish.cached {
                                Button { store.find(wish, saved: true) } label: { Image(systemName: "clock.arrow.circlepath") }
                                    .help("View saved editions").accessibilityLabel("Saved editions for " + wish.title)
                            }
                            if wish.author.isEmpty {
                                Button("Add author…") {
                                    author = ""
                                    needsAuthor = wish
                                }
                            } else if wish.owned {
                                Label("In library", systemImage: "checkmark.circle").foregroundStyle(Color.highlight)
                            } else if hasDownload {
                                Button("View download") { store.tab = .downloads }
                            }
                            Group {
                                if !wish.owned && !wish.author.isEmpty && !hasDownload {
                                    Menu {
                                        Button("Check this book") { store.checkWishlist(only: [wish.id]) }
                                            .disabled(!canCheck)
                                    } label: {
                                        Text("Find editions")
                                    } primaryAction: {
                                        store.find(wish)
                                    }
                                } else {
                                    Button("Find editions") { store.find(wish) }
                                }
                            }
                            .fixedSize()
                            .disabled(store.selectedSources.isEmpty)
                            Button { store.wishlist("remove", id: wish.id) } label: { Image(systemName: "minus.circle") }
                                .buttonStyle(.plain).help("Remove from wishlist")
                                .accessibilityLabel("Remove " + wish.title + " from wishlist")
                        }
                    }
                }
            }
        }
        .disabled(store.foregroundBusy)
        .sheet(item: $needsAuthor) { wish in
            VStack(alignment: .leading, spacing: 12) {
                Text(wish.title).font(.headline)
                TextField("Author", text: $author).textFieldStyle(.roundedBorder)
                HStack {
                    Spacer()
                    Button("Cancel") { needsAuthor = nil }.keyboardShortcut(.cancelAction)
                    Button("Add author") {
                        store.run("wishlist", "Updating wishlist…", ["command": "add", "wish": wish.id,
                                  "title": wish.title, "author": author])
                        needsAuthor = nil
                    }.disabled(blank(author)).keyboardShortcut(.defaultAction)
                }
            }.padding().frame(width: 340)
        }
        .alert("Clear active wishes?", isPresented: $clearing) {
            Button("Clear Active", role: .destructive) { store.wishlist("clear") }
            Button("Cancel", role: .cancel) {}
        } message: { Text("Completed wishes, files and downloads will stay as they are.") }
        if !store.completedWishes.isEmpty {
            SectionCard(title: "Completed (\(store.completedWishes.count))", systemImage: "checkmark.circle") {
                HStack {
                    Text("Verified downloads, newest first").foregroundStyle(.secondary)
                    Spacer()
                    Button("Clear Completed…") { clearingCompleted = true }
                }
                LazyVStack(spacing: 12) {
                    ForEach(store.completedWishes) { wish in
                        Divider()
                        HStack {
                            label(wish)
                            Spacer()
                            if let stamp = wish.completedAt {
                                Text(Date(timeIntervalSince1970: stamp).formatted(date: .abbreviated, time: .shortened))
                                    .foregroundStyle(.secondary)
                            }
                        }
                    }
                }
            }
            .disabled(store.foregroundBusy)
            .alert("Clear completed wishes?", isPresented: $clearingCompleted) {
                Button("Clear Completed", role: .destructive) { store.wishlist("clearCompleted") }
                Button("Cancel", role: .cancel) {}
            } message: { Text("Active wishes, files and Downloads history will stay as they are.") }
        }
    }

    private func label(_ wish: Wish) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(wish.title).font(.headline).fixedSize(horizontal: false, vertical: true)
            if !wish.author.isEmpty { Text(wish.author).foregroundStyle(.secondary) }
        }
    }

    private func csv(_ command: String) {
        let panel: NSSavePanel = command == "import" ? NSOpenPanel() : NSSavePanel()
        panel.allowedContentTypes = [.commaSeparatedText]
        switch command {
        case "import":
            panel.message = "Choose a UTF-8 CSV with title,author columns. Both are required."
            if store.options?.checksWishlist == true { panel.message += " New wishes can start downloads immediately." }
        case "template":
            panel.nameFieldStringValue = "Wishlist Template.csv"
            panel.message = "Fill in one book per row below the title and author headings, then import the CSV."
        default:
            panel.nameFieldStringValue = "Wishlist.csv"
            panel.message = "Save active wishes to a new file."
        }
        guard panel.runModal() == .OK, let url = panel.url else { return }
        store.wishlist(command, path: url.path)
    }

    private var canCheck: Bool {
        !store.foregroundBusy && !store.selectedSources.isEmpty &&
            store.wishlistCheck == nil && store.activities[.wishlistCheck] == nil
    }

    private func blank(_ text: String) -> Bool { text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
    private var empty: Bool { blank(store.wishTitle) || blank(store.wishAuthor) }

    private func add() {
        guard !empty, !store.foregroundBusy else { return }
        store.wishlist("add")
        focusTitle = true
    }
}
