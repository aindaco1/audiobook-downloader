import Network
import SystemConfiguration

/// Keep the route in memory only. A Wi-Fi switch can keep the same interface.
@MainActor final class NetworkChanges {
    enum Change { case offline, initial, changed }
    private var monitor: NWPathMonitor?
    private var pending: Task<Void, Never>?
    private var previous: String?
    private var disconnected = false

    func changed(to route: String?) -> Bool {
        guard let route else {
            disconnected = previous != nil
            return false
        }
        defer { previous = route; disconnected = false }
        return previous != nil && (disconnected || previous != route)
    }

    func start(_ notify: @escaping @MainActor (Change) -> Void) {
        guard monitor == nil else { return }
        let monitor = NWPathMonitor()
        self.monitor = monitor
        monitor.pathUpdateHandler = { [weak self] path in
            let route = Self.route(path)
            Task { @MainActor [weak self] in
                guard let self else { return }
                if route == nil {
                    self.pending?.cancel()
                    notify(.offline)
                } else if self.previous == nil {
                    notify(.initial)
                }
                guard self.changed(to: route) else { return }
                // Allow DHCP, routing and the previous helper session to settle.
                self.pending?.cancel()
                self.pending = Task {
                    do { try await Task.sleep(for: .seconds(5)) } catch { return }
                    notify(.changed)
                }
            }
        }
        monitor.start(queue: DispatchQueue(label: "audiobooks.network"))
    }

    nonisolated private static func route(_ path: NWPath) -> String? {
        guard path.status == .satisfied else { return nil }
        var parts = path.gateways.map { String(describing: $0) }.sorted()
        parts += path.availableInterfaces.filter { path.usesInterfaceType($0.type) }.map(\.name).sorted()
        if let state = SCDynamicStoreCopyValue(nil, "State:/Network/Global/IPv4" as CFString) as? [String: Any],
           let name = state["PrimaryInterface"] as? String {
            parts.append(name)
            let key = "State:/Network/Interface/\(name)/IPv4"
            if let info = SCDynamicStoreCopyValue(nil, key as CFString) as? [String: Any] {
                parts += info["Addresses"] as? [String] ?? []
                parts.append(info["NetworkSignature"] as? String ?? "")
            }
        }
        return parts.joined(separator: "|")
    }

    deinit { monitor?.cancel(); pending?.cancel() }
}
