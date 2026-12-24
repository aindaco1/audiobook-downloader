import SwiftUI
import UniformTypeIdentifiers

struct WishlistView: View {
    @ObservedObject var store: Store
    @State private var clearing = false
    @State private var clearingCompleted = false
    @FocusState private var focusTitle: Bool

    var body: some View {
        SectionCard(title: "Wishlist", systemImage: "bookmark") {
            HStack {
                TextField("Book title", text: $store.wishTitle).focused($focusTitle)
                TextField("Author (optional)", text: $store.wishAuthor)
                Button("Add") { add() }.buttonStyle(.borderedProminent).disabled(empty)
            }
            .textFieldStyle(.roundedBorder).controlSize(.large).onSubmit { add() }
            .disabled(store.foregroundBusy)
            HStack {
                Button("Import CSV…") { csv(importing: true) }
                Button("Export CSV…") { csv(importing: false) }.disabled(store.wishes.isEmpty)
                Text("Title and author · Exports active wishes").font(.callout).foregroundStyle(.secondary)
            }.disabled(store.foregroundBusy)
            Divider()
            if let options = store.options {
                let model = Binding(get: { store.options ?? options }, set: { store.save($0) })
                HStack {
                    Toggle("Check and queue every", isOn: model.checksWishlist)
                    TextField("Hours", value: model.checkHours, format: .number.grouping(.never))
                        .frame(width: 54).textFieldStyle(.roundedBorder).accessibilityLabel("Check interval in hours")
                    Text(options.checkHours == 1 ? "hour" : "hours")
                    Spacer()
                    if store.wishlistCheck != nil {
                        Button("Stop check") { store.cancelWishlistCheck() }
                    } else {
                        Button("Check & queue now") { store.checkWishlist() }
                            .buttonStyle(.borderedProminent)
                            .disabled(store.wishes.isEmpty || store.selectedSources.isEmpty || store.foregroundBusy ||
                                      store.activities[.wishlistCheck] != nil)
                    }
                }
                VStack(alignment: .leading, spacing: 4) {
                    Text("Checks use the title and author to download the largest matching single M4B. Keep the app open. Network choices reset at launch.")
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
                Text("Add a title, import a CSV or bookmark an edition in Search.").foregroundStyle(.secondary)
            } else {
                HStack {
                    Text("Wishes without an author need an individual search.").font(.callout).foregroundStyle(.secondary)
                    Spacer()
                    Button("Clear Active…") { clearing = true }
                }
                LazyVStack(spacing: 12) {
                    ForEach(store.wishes) { wish in
                        Divider()
                        HStack(spacing: 12) {
                            label(wish)
                            Spacer()
                            if wish.cached {
                                Button { store.find(wish, saved: true) } label: { Image(systemName: "clock.arrow.circlepath") }
                                    .help("View saved editions").accessibilityLabel("Saved editions for " + wish.title)
                            }
                            Button("Find editions") { store.find(wish) }.disabled(store.selectedSources.isEmpty)
                            if wish.owned {
                                Label("In library", systemImage: "checkmark.circle").foregroundStyle(Color.highlight)
                            } else if store.hasDownload(wish) {
                                Button("View download") { store.tab = .downloads }
                            } else {
                                Button("Find & queue") { store.find(wish, queue: true) }.buttonStyle(.borderedProminent)
                                    .disabled(store.selectedSources.isEmpty)
                            }
                            Button { store.wishlist("remove", id: wish.id) } label: { Image(systemName: "minus.circle") }
                                .buttonStyle(.plain).help("Remove from wishlist")
                                .accessibilityLabel("Remove " + wish.title + " from wishlist")
                        }
                    }
                }
            }
        }
        .disabled(store.foregroundBusy)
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

    private func csv(importing: Bool) {
        let panel: NSSavePanel = importing ? NSOpenPanel() : NSSavePanel()
        panel.allowedContentTypes = [.commaSeparatedText]
        if !importing { panel.nameFieldStringValue = "Wishlist.csv" }
        panel.message = importing ? "Choose a UTF-8 CSV with title,author columns." : "Save active wishes to a new file."
        guard panel.runModal() == .OK, let url = panel.url else { return }
        store.wishlist(importing ? "import" : "export", path: url.path)
    }

    private var empty: Bool { store.wishTitle.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }

    private func add() {
        guard !empty, !store.foregroundBusy else { return }
        store.wishlist("add")
        focusTitle = true
    }
}
