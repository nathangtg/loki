import Foundation
import Network

/// Observes macOS network reachability so LOKI's UI can display an accurate
/// "Offline • 100% Local" badge when Wi-Fi / internet is disconnected.
@MainActor
final class NetworkStatusMonitor: ObservableObject {
    @Published private(set) var isOffline: Bool = false

    private let monitor = NWPathMonitor()
    private let queue = DispatchQueue(label: "loki.network.monitor", qos: .utility)

    init() {
        monitor.pathUpdateHandler = { [weak self] path in
            let offline = path.status != .satisfied
            Task { @MainActor [weak self] in
                guard let self, self.isOffline != offline else { return }
                self.isOffline = offline
            }
        }
        monitor.start(queue: queue)
    }

    deinit {
        monitor.cancel()
    }
}
