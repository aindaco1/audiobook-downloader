import Combine
import Sparkle

/// Run at most once per process, after the library has opened.
struct LaunchCheck {
    private var pending = true
    mutating func take(automatic: Bool, busy: Bool, available: Bool) -> Bool {
        guard pending, !busy else { return false }
        pending = false
        return automatic && available
    }
}

/// Keep the signed update feed, but let active transfers finish before relaunch.
@MainActor final class AppUpdateController: NSObject, ObservableObject, SPUUpdaterDelegate {
    @Published private(set) var canCheckForUpdates = false
    @Published private(set) var automaticallyChecksForUpdates = false
    @Published private(set) var lastCheck: Date?
    private lazy var controller = SPUStandardUpdaterController(
        startingUpdater: true, updaterDelegate: self, userDriverDelegate: nil)
    private var resumeInstall: (() -> Void)?
    private var didStart = false
    private var launch = LaunchCheck()
    var busy = false {
        didSet {
            if !busy, let resume = resumeInstall {
                resumeInstall = nil
                resume()
            } else if !busy && didStart {
                checkIfReady()
            }
        }
    }

    func checkOnLaunch() {
        guard !didStart else { return }
        didStart = true
        let updater = controller.updater
        updater.publisher(for: \.canCheckForUpdates).assign(to: &$canCheckForUpdates)
        updater.publisher(for: \.automaticallyChecksForUpdates).assign(to: &$automaticallyChecksForUpdates)
        updater.publisher(for: \.lastUpdateCheckDate).assign(to: &$lastCheck)
        checkIfReady()
    }

    private func checkIfReady() {
        let updater = controller.updater
        if launch.take(automatic: updater.automaticallyChecksForUpdates, busy: busy, available: updater.canCheckForUpdates) {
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
