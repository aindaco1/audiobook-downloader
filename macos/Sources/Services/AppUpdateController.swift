import Combine
import Sparkle

/// Keep the signed update feed, but let active transfers finish before relaunch.
@MainActor final class AppUpdateController: NSObject, ObservableObject, SPUUpdaterDelegate {
    @Published private(set) var canCheckForUpdates = false
    @Published private(set) var automaticallyChecksForUpdates = false
    private lazy var controller = SPUStandardUpdaterController(
        startingUpdater: true, updaterDelegate: self, userDriverDelegate: nil)
    private var resumeInstall: (() -> Void)?
    private var didStart = false
    var busy = false {
        didSet {
            if !busy, let resume = resumeInstall {
                resumeInstall = nil
                resume()
            }
        }
    }

    func checkOnLaunch() {
        guard !didStart else { return }
        didStart = true
        let updater = controller.updater
        updater.publisher(for: \.canCheckForUpdates).assign(to: &$canCheckForUpdates)
        updater.publisher(for: \.automaticallyChecksForUpdates).assign(to: &$automaticallyChecksForUpdates)
        if updater.automaticallyChecksForUpdates && updater.canCheckForUpdates && !busy {
            updater.checkForUpdatesInBackground()
        }
    }

    func setAutomaticChecks(_ enabled: Bool) {
        controller.updater.automaticallyChecksForUpdates = enabled
    }

    func checkForUpdates() {
        if canCheckForUpdates && !busy { controller.checkForUpdates(nil) }
    }

    func updater(_ updater: SPUUpdater, mayPerform updateCheck: SPUUpdateCheck) throws {
        if busy { throw CocoaError(.userCancelled) }
    }

    func updater(_ updater: SPUUpdater, shouldPostponeRelaunchForUpdate item: SUAppcastItem,
                 untilInvokingBlock installHandler: @escaping () -> Void) -> Bool {
        if busy { resumeInstall = installHandler }
        return busy
    }
}
