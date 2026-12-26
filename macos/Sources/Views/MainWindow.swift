import SwiftUI

extension Color {
    static let highlight = Color(red: 0, green: 229/255, blue: 1)
    static let ink = Color(red: 4/255, green: 5/255, blue: 6/255)
}

struct MainWindow: View {
    @ObservedObject var store: Store
    @ObservedObject var updater: AppUpdateController
    @FocusState private var focused: Bool
    @State private var showLibrary = false
    @State private var showChapters = false

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text("Audiobook Downloader").font(.system(size: 28, weight: .medium, design: .rounded))
                Spacer()
                Menu {
                    Button("Open Folder", systemImage: "folder") { store.openLibrary() }
                    Button("Scan & Repair…", systemImage: "stethoscope") { showLibrary = true }
                        .disabled(store.foregroundBusy || store.transferring)
                } label: {
                    Label("Library", systemImage: "folder")
                }.fixedSize().disabled(store.folder == nil)
            }.padding(.bottom, 18)
            Picker("View", selection: $store.tab) {
                Label("Search", systemImage: "magnifyingglass").tag(Store.Tab.search)
                Label("Wishlist", systemImage: "bookmark").tag(Store.Tab.wishlist)
                Label("Downloads", systemImage: "arrow.down.circle").tag(Store.Tab.downloads)
                Label("Network", systemImage: "network").tag(Store.Tab.network)
            }.labelsHidden().pickerStyle(.segmented)
            ForEach([Store.Operation.foreground, .probe], id: \.self) { op in
                if let task = store.activities[op] {
                    HStack(spacing: 14) {
                        VStack(alignment: .leading, spacing: 6) {
                            if op == .probe {
                                Text(task.title).font(.headline).lineLimit(1)
                            }
                            if op == .foreground || task.message != task.title {
                                Text(task.message).lineLimit(2).monospacedDigit().font(.callout)
                                    .foregroundStyle(.secondary)
                            }
                            ProgressView(value: task.fraction).progressViewStyle(.linear)
                        }
                        if store.options != nil {
                            Button(op == .probe ? "Stop check" : "Cancel") { store.stop(op) }
                                .disabled(task.stopping).help("Stop " + task.title)
                        }
                    }.padding(.top, 14)
                }
            }
            ZStack {
                // Keep the native scroll views alive across tab switches. Only a
                // new set of results should reset the search position.
                page(.search).id(store.results?.ticket)
                page(.wishlist)
                page(.downloads)
                if store.tab == .network { page(.network) }
            }
        }
        .padding(.horizontal, 24).padding(.top, 16)
        .frame(minWidth: 720, maxWidth: 1080, minHeight: 530)
        .frame(maxWidth: .infinity).background(Color.ink).tint(.highlight).preferredColorScheme(.dark)
        .toolbar {
            Button { updater.checkForUpdates() } label: { Image(systemName: "arrow.down.circle") }
                .help("Check for updates").disabled(!updater.canCheckForUpdates || store.busy)
            SettingsLink { Image(systemName: "gearshape") }.help("Settings")
        }
        .task {
            while !Task.isCancelled {
                await store.refreshBatch()
                try? await Task.sleep(for: .seconds(2))
            }
        }
        .onChange(of: store.tab) { _, tab in
            if tab == .wishlist && !store.foregroundBusy { store.wishlist() }
            if tab == .network && store.checked == nil { store.checkNetwork() }
            focused = tab == .search && store.results == nil
        }
        .onChange(of: store.options.map { _ in store.enabled }, initial: true) { _, enabled in
            if enabled != nil { store.checkNetwork() }
        }
        .onChange(of: store.foregroundBusy) { _, busy in
            if !busy && store.tab == .search && store.results == nil { focused = true }
        }
        .alert("Could not finish", isPresented: Binding(get: { store.failure != nil }, set: { if !$0 { store.failure = nil } })) {
            Button("OK") { store.failure = nil }
        } message: { Text(store.failure ?? "") }
        .alert(store.confirm?.edition.title ?? "Download", isPresented: Binding(get: { store.confirm != nil },
            set: { if !$0 { store.confirm = nil } }), presenting: store.confirm) { request in
            Button(request.edition.route == "Join" ? "Join and verify" : "Try anyway") {
                store.accept(request)
            }
            Button("Cancel", role: .cancel) {}
        } message: { request in Text(request.message) }
        .sheet(isPresented: $showLibrary) { LibraryMaintenance(store: store) }
        .sheet(isPresented: $showChapters) {
            VStack(alignment: .leading) {
                Text("Chapters").font(.title2)
                List(Array((store.info?.chapters ?? []).enumerated()), id: \.offset) { i, title in
                    Text("\(i+1)    \(title)").textSelection(.enabled)
                }
                Button("Done") { showChapters = false }.keyboardShortcut(.defaultAction)
            }.padding(20).frame(width: 530, height: 460)
        }
    }

    @ViewBuilder private func page(_ tab: Store.Tab) -> some View {
        let active = store.tab == tab
        let page = ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                if tab != .network, let info = store.info, let title = info.message {
                    SectionCard(title: title, systemImage: "checkmark.circle") {
                        if let detail = info.detail { BookFacts(facts: info.facts, fallback: detail) }
                        Notices(values: info.warnings ?? [])
                        HStack {
                            if let path = info.path {
                                Button("Reveal in Finder") { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)]) }
                            }
                            if !(info.chapters ?? []).isEmpty { Button("Chapters…") { showChapters = true } }
                            Spacer()
                            Button("Dismiss") { store.info = nil }
                        }
                    }
                }
                switch tab {
                case .search: search
                case .wishlist: WishlistView(store: store)
                case .downloads: downloads
                case .network: network
                }
            }
            .padding(.vertical, 18).padding(.horizontal, 1)
        }
        .opacity(active ? 1 : 0)
        .allowsHitTesting(active)
        .disabled(!active)
        .accessibilityHidden(!active)
        if tab == .wishlist {
            page.modifier(WishlistScroll(ready: active && !store.foregroundBusy))
        } else {
            page
        }
    }

    @ViewBuilder private var search: some View {
        SectionCard(title: "Find an audiobook", systemImage: "books.vertical") {
            HStack {
                Picker("Search by", selection: $store.field) {
                    Text("Title").tag("title")
                    Text("Author").tag("author")
                }.labelsHidden().pickerStyle(.segmented).frame(width: 150)
                TextField(store.field == "title" ? "Book title" : "Author name", text: $store.query)
                    .textFieldStyle(.roundedBorder).focused($focused).onSubmit { store.search() }
                Button("Search") { store.search() }.buttonStyle(.borderedProminent)
                    .disabled(store.query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || store.selectedSources.isEmpty)
            }.controlSize(.large)
            .onChange(of: store.field) { _, field in
                if field == "author" { store.authorFilter = ""; store.showAuthorFilter = false }
            }
            if store.field == "title" && store.showAuthorFilter {
                HStack {
                    Text("Author").foregroundStyle(.secondary)
                    TextField("Optional author", text: $store.authorFilter).onSubmit { store.search() }
                    Button("Clear filter") { store.authorFilter = ""; store.showAuthorFilter = false }
                }
            }
            Text("Try (crime OR mystery) AND punishment NOT collection. Use quotes for exact phrases.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            networkFilters
            HStack {
                Toggle("Include collections and other editions", isOn: $store.expanded)
                Spacer()
                if store.field == "title" && !store.showAuthorFilter {
                    Button("Add author filter") { store.showAuthorFilter = true }
                }
            }
            if store.results == nil {
                Divider()
                Label("English first, then Spanish. Single M4Bs with chapters are preferred.", systemImage: "headphones")
                    .foregroundStyle(.secondary)
                if store.enabled {
                    Label(store.options?.sharing == true ? "Soulseek shares completed M4Bs while connected. Peers can see your IP and searches." :
                          "Soulseek is on. Peers can see your IP and searches.", systemImage: "person.2")
                        .font(.callout).foregroundStyle(.secondary)
                }
            }
        }.disabled(store.foregroundBusy)
        if let result = store.results, let all = result.books {
            let books = store.editions
            let count = store.m4bOnly ? "\(books.count) of \(all.count)" : "\(books.count)"
            SectionCard(title: all.isEmpty ? "No matching editions" : "Editions (\(count))", systemImage: "list.bullet") {
                HStack {
                    Picker("Sort by", selection: $store.resultOrder) {
                        ForEach(Store.ResultOrder.allCases, id: \.self) { Text($0.rawValue).tag($0) }
                    }.fixedSize()
                    Spacer()
                    Toggle("M4B only", isOn: $store.m4bOnly).toggleStyle(.checkbox)
                        .help("Only listings with one M4B file. Excludes tracks that need joining.")
                }
                if !all.isEmpty && books.isEmpty {
                    Text("No single M4B files. Uncheck M4B only to see all formats.").foregroundStyle(.secondary)
                }
                Notices(values: result.warnings ?? [])
                if let hidden = result.hidden, hidden > 0 {
                    Text("\(hidden) hidden. Include collections and other editions to see more.").foregroundStyle(.secondary)
                }
                LazyVStack(alignment: .leading, spacing: 14) {
                    ForEach(books) { book in
                        edition(book).padding(.top, 14).overlay(alignment: .top) { Divider() }
                    }
                }.disabled(store.foregroundBusy)
            }
        }
    }

    @ViewBuilder private var networkFilters: some View {
        HStack(spacing: 12) {
            Text("Networks").foregroundStyle(.secondary)
            ForEach(store.endpoints) { row in
                if let source = row.source {
                    Toggle(row.name, isOn: Binding(get: { store.selectedSources.contains(source) }, set: { include in
                        if include { store.excludedSources.remove(source) }
                        else { store.excludedSources.insert(source) }
                    }))
                    .disabled(!store.available(row))
                    .help(store.offline ? "Offline" : [row.state, row.detail].filter { !$0.isEmpty }.joined(separator: " · "))
                }
            }
            Spacer()
            if store.checkingNetwork {
                ProgressView().accessibilityLabel("Checking search networks")
            } else {
                Button { store.checkNetwork() } label: { Image(systemName: "arrow.clockwise") }
                    .buttonStyle(.plain).help("Refresh search networks").accessibilityLabel("Refresh search networks")
            }
        }.toggleStyle(.checkbox).controlSize(.small)
        if !store.checkingNetwork && store.selectedSources.isEmpty {
            Text(store.endpoints.contains(where: store.available) ? "Select a network to search." : "No networks available. Refresh or check Network for details.")
                .font(.callout).foregroundStyle(.secondary)
        }
    }

    private func edition(_ book: Edition) -> some View {
        HStack(spacing: 16) {
            VStack(alignment: .leading, spacing: 5) {
                Text([book.source, book.route, book.collection ? "Collection" : "", book.facts?["Availability"] ?? ""].filter { !$0.isEmpty }.joined(separator: "   ·   "))
                    .font(.system(.caption, design: .monospaced)).foregroundStyle(Color.highlight)
                Text(book.title).font(.title3.weight(.medium)).textSelection(.enabled)
                Text(book.author + (book.narrator.isEmpty ? "" : "   ·   Read by " + book.narrator))
                BookFacts(facts: book.facts, fallback: book.detail, listing: true)
            }
            Spacer()
            Button { store.wishlist("add", book: book) } label: { Image(systemName: "bookmark") }
                .buttonStyle(.plain).help("Save to wishlist").accessibilityLabel("Save " + book.title + " to wishlist")
            if store.existing(book) != nil || store.inBatch(book.title) {
                Button("View download") { store.tab = .downloads }
            } else {
                Button(book.action) { store.choose(book) }
            }
            Menu {
                Button("Copy link") { store.run("copy", "Getting link…", edition: book) }
                if ["P2P", "Resume"].contains(book.route) {
                    Button("Check peers") { store.run("probe", "Checking peers…", edition: book) }
                        .disabled(store.activities[.probe] != nil)
                }
            } label: { Image(systemName: "ellipsis.circle") }.menuStyle(.borderlessButton).fixedSize()
                .accessibilityLabel("More actions for \(book.title)")
        }
    }

    @ViewBuilder private var downloads: some View {
        DownloadList(store: store)
        SectionCard(title: "Local audiobooks", systemImage: "waveform") {
            Text(store.options?.download ?? "").foregroundStyle(.secondary).textSelection(.enabled)
            HStack {
                Button("Open folder") { store.openLibrary() }
                Button("Inspect M4B…") { store.file("check") }
                Button("Repair M4B…") { store.file("repair") }.disabled(store.transferring)
            }.disabled(store.foregroundBusy)
            Text(store.options?.cleanupEnabled == false ? "Repairs keep the original and verify the audio without re-encoding it." :
                 "New repair backups go to Trash only after verification with complete metadata.")
                .font(.callout).foregroundStyle(.secondary)
        }
    }

    private var network: some View {
        SectionCard(title: "Provider status", systemImage: "network") {
            HStack {
                Text(store.checked.map { "Checked at " + $0.formatted(date: .omitted, time: .standard) } ?? "Check connections from this Mac.")
                    .foregroundStyle(.secondary)
                Spacer()
                SoulseekAccountButton(store: store)
                if store.checkingNetwork {
                    ProgressView().controlSize(.small)
                    Button("Cancel") { store.stop(.network) }
                } else {
                    Button("Refresh") { store.checkNetwork() }
                }
            }
            if let status = store.soulseekStatus {
                Text(status).font(.callout).foregroundStyle(.secondary)
            }
            ForEach(store.endpoints) { row in
                Divider()
                HStack {
                    Image(systemName: row.reachable ? "checkmark.circle.fill" : row.state == "Off" ? "minus.circle" : "exclamationmark.triangle")
                        .foregroundStyle(row.reachable ? Color.highlight : row.state == "Off" ? Color.gray : Color.orange)
                    Text(row.name).fontWeight(.medium)
                    Spacer()
                    VStack(alignment: .trailing) {
                        Text(row.state)
                        if !row.detail.isEmpty { Text(row.detail).font(.caption).foregroundStyle(.secondary) }
                    }
                    Text(row.ms > 0 ? "\(row.ms) ms" : "—").monospacedDigit().foregroundStyle(.secondary).frame(width: 84, alignment: .trailing)
                }
            }
            Text("Soulseek reports the active session or tests sign-in without sharing. Peer availability can vary.").font(.callout).foregroundStyle(.secondary)
        }
    }
}

struct Notices: View {
    let values: [String]

    var body: some View {
        if !values.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                ForEach(values.indices, id: \.self) { i in
                    let note = values[i]
                    let parts = note.components(separatedBy: ": ")
                    let hasSource = parts.count > 1 && parts[0].count <= 32
                    let warning = ["unavailable", "fail", "timed out", "damaged", "skipped", "error"]
                        .contains { note.localizedCaseInsensitiveContains($0) }
                    HStack(alignment: .firstTextBaseline, spacing: 7) {
                        Image(systemName: warning ? "exclamationmark.triangle" : "info.circle")
                            .foregroundStyle(warning ? Color.orange : Color.highlight)
                            .frame(width: 14).accessibilityHidden(true)
                        if hasSource {
                            Text(parts[0]).fontWeight(.medium)
                        }
                        Text(hasSource ? parts.dropFirst().joined(separator: ": ") : note)
                            .foregroundStyle(.secondary).textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                    }.accessibilityElement(children: .combine)
                }
            }
            .font(.callout).padding(.horizontal, 10).padding(.vertical, 7)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 7))
        }
    }
}
