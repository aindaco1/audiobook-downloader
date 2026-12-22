import SwiftUI

@main
struct DownloaderApp: App {
    @StateObject private var store = Store(directory: Engine.home)
    @StateObject private var updater = AppUpdateController()
    var body: some Scene {
        Window("Audiobook Downloader", id: "main") {
            MainWindow(store: store, updater: updater)
                .onAppear {
                    store.connection.start { [weak model = store] in model?.networkChanged($0) }
                    store.run("settings", "Opening library…")
                    updater.busy = store.busy
                    updater.checkOnLaunch()
                }
                .onChange(of: store.busy) { _, busy in updater.busy = busy }
                .onReceive(NotificationCenter.default.publisher(for: NSApplication.willTerminateNotification)) { _ in store.stopAll() }
                .interactiveDismissDisabled(store.busy)
        }
        .defaultSize(width: 882, height: 720)
        .commands {
            CommandGroup(after: .appInfo) {
                Button("Check for Updates…") { updater.checkForUpdates() }
                    .disabled(store.busy || !updater.canCheckForUpdates)
            }
        }
        Settings {
            PreferencesView(store: store, updater: updater)
        }
    }
}
