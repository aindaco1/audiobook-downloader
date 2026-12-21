import SwiftUI

struct SoulseekAccountButton: View {
    @ObservedObject var store: Store
    @State private var showing = false

    var body: some View {
        Button("Manage Soulseek Account…") { showing = true }
            .sheet(isPresented: $showing) { SoulseekAccountView(store: store) }
    }
}

private struct SoulseekAccountView: View {
    @ObservedObject var store: Store
    @Environment(\.dismiss) private var dismiss
    @State private var username = ""
    @State private var password = ""
    @State private var confirmForget = false

    private var busy: Bool { store.activities[.account] != nil }
    private var saved: String { store.account?.username ?? "" }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Text("Soulseek account").font(.title2.bold())
                Spacer()
                if busy { ProgressView().controlSize(.small) }
                Button("Refresh") { check("status") }.disabled(busy)
            }
            if let account = store.account {
                LabeledContent("Mac app login", value: saved.isEmpty ? "None saved" : saved)
                    .lineLimit(1).truncationMode(.middle).textSelection(.enabled)
                LabeledContent("Session", value: account.session)
                LabeledContent("Sharing", value: account.sharing ? "\(account.eligible) eligible M4Bs during sessions" : "Off")
                HStack {
                    Text(account.enabled ? "Search enabled" : "Search off")
                    Spacer()
                    if let date = store.accountChecked { Text("Checked \(date.formatted(date: .omitted, time: .standard))") }
                }.font(.callout).foregroundStyle(.secondary)
            }
            Text("Searches and transfers connect on demand. Login tests close automatically without sharing. The terminal uses a separate Keychain entry.")
                .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack {
                Button("Test Login") { check("test") }
                Button("Forget Login…", role: .destructive) { confirmForget = true }
            }.disabled(busy || saved.isEmpty)
            Divider()
            Text(saved.isEmpty ? "Add a login" : "Replace saved login").font(.headline)
            TextField("Soulseek username", text: $username)
                .textContentType(.username).disabled(busy)
            SecureField("Soulseek password", text: $password)
                .textContentType(.password).disabled(busy)
            Text("An unused username may create an account. The app saves the login in Keychain only after a successful server reply. Enable Search Soulseek in Settings to use it.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if let error = store.accountError {
                Text(error).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
            } else if let note = store.account?.note, !note.isEmpty && !busy {
                Text(note).foregroundStyle(.secondary)
            }
            HStack {
                Button("Test & Save Login") {
                    store.run("account", "Testing login…", ["command": "login", "username": username, "password": password])
                    password = ""
                }.disabled(busy || username.trimmingCharacters(in: .whitespaces).isEmpty || password.isEmpty)
                Spacer()
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
            }
        }
        .padding(24).frame(width: 530)
        .onAppear {
            username = saved
            check("status")
        }
        .onChange(of: saved) { _, name in username = name }
        .onDisappear { password = "" }
        .alert("Forget the app login?", isPresented: $confirmForget) {
            Button("Forget Login", role: .destructive) {
                password = ""
                check("forget")
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Removes this app’s Keychain entry and turns off Soulseek for the app and terminal. A generated password may be lost. The terminal login and remote account remain.")
        }
    }

    private func check(_ command: String) {
        store.run("account", "Checking Soulseek…", ["command": command])
    }
}
