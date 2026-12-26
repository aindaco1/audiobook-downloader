import SwiftUI

struct LibraryMaintenance: View {
    @ObservedObject var store: Store
    @Environment(\.dismiss) private var dismiss
    @State private var selection = Set<String>()
    @State private var force = false
    @State private var url = ""
    @State private var libraryID = ""
    @State private var password = ""
    @State private var automatic = false
    @State private var confirmation: String?

    private var busy: Bool { store.foregroundBusy || store.transferring || store.activities[.shelfSync] != nil }

    private func run(_ command: String, _ args: [String: Any] = [:]) {
        guard !busy else { return }
        selection.removeAll()
        store.run("maintenance", "Checking library…", args.merging(["command": command]) { _, new in new })
    }

    private func chosen(_ command: String) -> [String: String] {
        var selected = [String: String]()
        for row in store.audit where selection.contains(row.id) {
            if command == "sync" { selected[row.id] = row.syncToken }
            else if row.repairable { selected[row.id] = "" }
        }
        return selected
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("Scan & Repair").font(.title2.bold())
                Spacer()
                Toggle("Recheck unchanged files", isOn: $force)
                Button("Scan Library") { run("scan", ["force": force]) }
            }.disabled(busy)
            if let task = store.activities[.foreground] {
                HStack {
                    ProgressView().controlSize(.small)
                    Text(task.message).lineLimit(2).truncationMode(.middle)
                    Spacer()
                    if store.maintenance == "scan" {
                        Button("Stop") { store.stop(.foreground) }.disabled(task.stopping)
                    }
                }
            } else {
                Text(store.auditSummary ?? "Scanning checks local M4B files without changing them.")
                    .foregroundStyle(.secondary).textSelection(.enabled)
            }
            List(store.audit, selection: $selection) { row in
                VStack(alignment: .leading, spacing: 4) {
                    HStack {
                        Text(row.title).fontWeight(.medium)
                        Spacer()
                        Text(row.review ? "Review" : row.repairable ? "Ready to repair" : "Server")
                            .font(.caption)
                    }
                    if !row.issues.isEmpty {
                        Text(row.issues.joined(separator: " · ")).foregroundStyle(.secondary)
                    }
                    if let server = row.server { Text(server) }
                }.padding(.vertical, 4).tag(row.id)
            }.overlay {
                if store.audit.isEmpty {
                    ContentUnavailableView("No issues listed", systemImage: "books.vertical",
                        description: Text("Scan to check metadata, credits and chapters."))
                }
            }
            HStack {
                Button("Select Ready") {
                    selection = Set(store.audit.filter { $0.repairable && !$0.review }.map(\.id))
                }
                Text("\(selection.count) selected").foregroundStyle(.secondary)
                Spacer()
                if store.shelfConnected {
                    Button("Sync Selected…") { confirmation = "sync" }.disabled(chosen("sync").isEmpty)
                }
                Button("Repair Selected…") { confirmation = "repair" }.disabled(chosen("repair").isEmpty)
            }.disabled(busy)
            Divider()
            DisclosureGroup(store.shelfConnected ? "Audiobookshelf connected" : "Audiobookshelf (optional)") {
                VStack(alignment: .leading) {
                    Toggle("Automatically sync verified downloads and repairs", isOn: Binding(
                        get: { store.shelfConnected ? store.shelfAutomatic : automatic },
                        set: { value in
                            if store.shelfConnected { run("automatic", ["automatic": value]) }
                            else { automatic = value }
                        }))
                    Text(store.activities[.shelfSync]?.message ?? store.shelfSummary ??
                         "Fill missing details and replace generic chapters. Conflicts stay for review.")
                        .foregroundStyle(.secondary)
                    if store.shelfConnected {
                        Button("Disconnect and remove key") { run("disconnect") }
                    } else {
                        TextField("Server URL (HTTPS or local loopback)", text: $url)
                        HStack {
                            TextField("Library ID", text: $libraryID)
                            SecureField("API key", text: $password)
                            Button("Connect") {
                                run("connect", ["url": url, "libraryID": libraryID, "password": password,
                                                "automatic": automatic])
                                password = ""
                            }.disabled(url.isEmpty || libraryID.isEmpty || password.isEmpty)
                        }
                    }
                }.padding(.top, 6)
            }.disabled(busy)
            HStack {
                Text("Repairs keep originals and leave uncertain details for review.").foregroundStyle(.secondary)
                Spacer()
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction).disabled(store.maintenance != nil)
            }
        }
        .padding(20).frame(width: 700, height: 560)
        .interactiveDismissDisabled(store.maintenance != nil)
        .alert(confirmation == "sync" ? "Update Audiobookshelf?" : "Repair local copies?",
               isPresented: Binding(get: { confirmation != nil }, set: { if !$0 { confirmation = nil } }),
               presenting: confirmation) { command in
            Button(command == "sync" ? "Sync" : "Repair") {
                run(command, ["selected": chosen(command)])
            }
            Button("Cancel", role: .cancel) {}
        } message: { command in
            let count = chosen(command).count
            Text(command == "sync"
                 ? "Apply the listed server changes for \(count) selected books. This can replace generic chapters. Local files stay unchanged."
                 : "Check \(count) selected books using your repair settings and catalog lookups. Only verified copies replace files. Originals stay in M4B Originals.")
        }
    }
}
