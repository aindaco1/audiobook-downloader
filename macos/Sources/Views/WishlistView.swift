import SwiftUI

struct WishlistView: View {
    @ObservedObject var store: Store
    @State private var clearing = false
    @FocusState private var focusTitle: Bool

    var body: some View {
        SectionCard(title: "Add to wishlist", systemImage: "bookmark") {
            HStack {
                TextField("Book title", text: $store.wishTitle).focused($focusTitle)
                TextField("Author (optional)", text: $store.wishAuthor)
                Button("Add") { add() }.buttonStyle(.borderedProminent)
                    .disabled(empty)
            }.textFieldStyle(.roundedBorder).controlSize(.large).onSubmit { add() }
            Text("Find & queue starts an exact single-file match. You can review other editions. Verified downloads leave your wishlist automatically.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        .disabled(store.foregroundBusy)
        SectionCard(title: "Saved shortlist", systemImage: "bookmark.fill") {
            if store.wishes.isEmpty {
                Text("Add a title above or bookmark an edition in Search.").foregroundStyle(.secondary)
            } else {
                let canSearch = !store.selectedSources.isEmpty
                if !canSearch {
                    Text(store.checkingNetwork ? "Checking networks…" : "Choose an available network in Search to find editions.")
                        .font(.callout).foregroundStyle(.secondary)
                }
                HStack {
                    Text("\(store.wishes.count) saved").foregroundStyle(.secondary)
                    Spacer()
                    Button("Clear wishlist…") { clearing = true }
                }
                ForEach(store.wishes) { wish in
                    Divider()
                    HStack(spacing: 12) {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(wish.title).font(.headline).fixedSize(horizontal: false, vertical: true)
                            if !wish.author.isEmpty { Text(wish.author).foregroundStyle(.secondary) }
                        }
                        Spacer()
                        if wish.cached {
                            Button { store.find(wish, saved: true) } label: { Image(systemName: "clock.arrow.circlepath") }
                                .help("View saved editions").accessibilityLabel("Saved editions for " + wish.title)
                        }
                        Button("Find editions") { store.find(wish) }.disabled(!canSearch)
                        if wish.owned {
                            Label("In library", systemImage: "checkmark.circle").foregroundStyle(Color.highlight)
                        } else if store.inBatch(wish.title) || store.downloads.contains(where: {
                            $0.edition.title == wish.title && (wish.author.isEmpty || $0.edition.author == wish.author) && $0.stage != .completed
                        }) {
                            Button("View download") { store.tab = .downloads }
                        } else {
                            Button("Find & queue") { store.find(wish, queue: true) }.buttonStyle(.borderedProminent)
                                .disabled(!canSearch)
                        }
                        Button { store.wishlist("remove", id: wish.id) } label: { Image(systemName: "minus.circle") }
                            .buttonStyle(.plain).help("Remove from wishlist")
                            .accessibilityLabel("Remove " + wish.title + " from wishlist")
                    }
                }
            }
        }
        .disabled(store.foregroundBusy)
        .alert("Clear the entire wishlist?", isPresented: $clearing) {
            Button("Clear wishlist", role: .destructive) { store.wishlist("clear") }
            Button("Cancel", role: .cancel) {}
        } message: { Text("Your library, saved files and download queue will stay as they are.") }
    }

    private var empty: Bool { store.wishTitle.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }

    private func add() {
        guard !empty, !store.foregroundBusy else { return }
        store.wishlist("add")
        focusTitle = true
    }
}
