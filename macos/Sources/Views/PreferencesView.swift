import SwiftUI

struct PreferencesView: View {
    @ObservedObject var store: Store
    @ObservedObject var updater: AppUpdateController
    @State private var confirm = false

    var body: some View {
        Form {
            if let options = store.options {
                let model = Binding(get: { store.options ?? options }, set: { store.save($0) })
                Section("Folders") {
                    folder("Download to", model, \.download)
                    folder("M4B Originals", model, \.originalsFolder)
                    folder("Share on Soulseek", model, \.share)
                    Toggle("Move verified originals to Trash", isOn: model.cleanupEnabled)
                    Text("Applies to new repair backups and source tracks after a successful join. Warnings or missing metadata keep the originals in place.")
                        .font(.callout).foregroundStyle(.secondary)
                }
                .disabled(store.busy)
                Section("Downloads") {
                    Stepper("Concurrent downloads: \(options.limit)", value: model.limit, in: Options.limits)
                        .monospacedDigit()
                    Text("A book waiting for peers gives the next book a turn. Lowering the limit lets active books finish.")
                        .font(.callout).foregroundStyle(.secondary)
                }
                Section("Search and transfers") {
                    Toggle("Include collections and alternate editions by default", isOn: model.expanded)
                    Toggle("Try other sources when a download stalls", isOn: model.auto)
                    Toggle("Retry stalled Soulseek downloads every five minutes or on network changes", isOn: model.networkRetry)
                        .disabled(!store.enabled)
                    Toggle("Search Soulseek", isOn: Binding(get: { store.enabled }, set: { value in
                        if value { confirm = true }
                        else { store.run("soulseek", "Disconnecting…", ["enable":false]) }
                    }))
                    Toggle("Stay connected while the Mac app is open", isOn: model.keepSoulseekOpen)
                        .disabled(!store.enabled && !options.keepSoulseekOpen)
                    Toggle("Share completed M4Bs during Soulseek sessions", isOn: model.sharing)
                    if let status = store.soulseekStatus {
                        Text(status).font(.callout).foregroundStyle(.secondary)
                    }
                    Text("Peers can see your IP, searches and shared book names, and can download shared audio. Choose only files you have permission to share.")
                        .font(.callout).foregroundStyle(.secondary)
                }
                .disabled(store.busy)
                Section {
                    SoulseekAccountButton(store: store)
                }
                Section("After downloading") {
                    Toggle("Standardize metadata and repair chapter numbering", isOn: model.repair)
                    Text("Replaces Comments with a short synopsis and looks up the original publication year.")
                        .font(.callout).foregroundStyle(.secondary)
                    Toggle("Find missing chapters and match titles to the recording", isOn: model.names).disabled(!options.repair)
                    Toggle("Shorten silences of 30 seconds or more", isOn: model.trimmingEnabled).disabled(!options.repair)
                        .help("Leaves a short pause, adjusts chapter times and keeps the uncut original.")
                    Toggle("Look for higher-quality covers", isOn: model.artwork)
                    Toggle("Hide filename extensions in Finder", isOn: model.hide)
                    Text("Finder’s “Show all filename extensions” setting takes precedence.").font(.callout).foregroundStyle(.secondary)
                }
                .disabled(store.busy)
                Section("Updates") {
                    LabeledContent("Installed version", value: Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "Development")
                    if let date = updater.lastCheck {
                        LabeledContent("Last check", value: date.formatted(date: .abbreviated, time: .shortened))
                    }
                    Toggle("Automatically check for updates", isOn: Binding(get: { updater.automaticallyChecksForUpdates },
                                                                           set: { updater.setAutomaticChecks($0) }))
                    Button("Check for Updates…") { updater.checkForUpdates() }.disabled(!updater.canCheckForUpdates)
                }
                .disabled(store.busy)
            } else { ProgressView("Loading settings…") }
        }
        .formStyle(.grouped).frame(width: 580, height: 740)
        .preferredColorScheme(.dark).tint(.highlight)
        .alert("Enable Soulseek?", isPresented: $confirm) {
            Button("Enable") { store.run("soulseek", "Connecting…", ["enable":true]) }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Use one Keychain login for the app and terminal. Peers can see your searches and IP. " +
                 (store.options?.keepSoulseekOpen == true ? "Soulseek will stay connected while the app is open. " : "") +
                 (store.options?.sharing == true ? "Completed M4Bs will be shared from " + (store.options?.share ?? "") : "File sharing is off."))
        }
    }

    private func folder(_ label: String, _ model: Binding<Options>, _ key: WritableKeyPath<Options, String>) -> some View {
        let path = model.wrappedValue[keyPath: key]
        let sharing = key == \Options.share
        let originals = key == \Options.originalsFolder
        return HStack {
            VStack(alignment: .leading, spacing: 4) {
                Text(label)
                Text(path).truncationMode(.middle).lineLimit(1).font(.callout)
                    .foregroundStyle(.secondary).help(path)
            }
            Spacer()
            if originals && model.wrappedValue.originals?.isEmpty == false {
                Button("Use Default") { model.wrappedValue.originals = nil }
                    .help("Keep future originals beside the library. Existing files stay where they are.")
            }
            Button("Choose…") {
                let panel = NSOpenPanel()
                panel.canChooseDirectories = true
                panel.canChooseFiles = false
                panel.canCreateDirectories = true
                panel.directoryURL = URL(fileURLWithPath: path)
                if originals {
                    panel.message = "Choose a dedicated folder for future backups and source tracks. Existing files stay where they are."
                } else {
                    panel.message = sharing ? "Completed M4Bs in this folder and its subfolders can be downloaded by other Soulseek users." :
                        "Books will be saved in folders named for each author."
                }
                panel.prompt = sharing ? "Choose share folder" : "Choose"
                if panel.runModal() == .OK, let url = panel.url {
                    var updated = model.wrappedValue
                    updated[keyPath: key] = url.path
                    if !updated.separateOriginals || ((sharing || originals) && ["/", NSHomeDirectory(), NSHomeDirectory() + "/Desktop"].contains(url.path)) {
                        let alert = NSAlert()
                        alert.messageText = updated.separateOriginals ? "Choose a dedicated audiobook folder." :
                            "Keep M4B Originals separate from the download and sharing folders."
                        alert.runModal()
                        return
                    }
                    model.wrappedValue = updated
                }
            }
        }
    }
}
