import AppKit
import Combine
import Foundation
import PortfolioCore

@MainActor
final class MenuBarModel: ObservableObject {
    static let shared = MenuBarModel()

    let store = PortfolioStore()
    @Published private(set) var runtimeStatus = "Starting portfolio…"
    @Published private(set) var isStarting = false

    private var supervisor: BackendSupervisor?
    private var socketManager: WebSocketManager?
    private var configuration: RuntimeConfiguration?
    private var storeSubscription: AnyCancellable?

    var menuTitle: String { store.menuTitle }

    var feedLabel: String {
        switch store.feedState {
        case .live:
            "Live prices"
        case let .cached(lastUpdate):
            "Cached · \(lastUpdate.formatted(.relative(presentation: .named)))"
        case .unavailable:
            "Prices unavailable"
        }
    }

    var feedSystemImage: String {
        switch store.feedState {
        case .live: "bolt.fill"
        case .cached: "clock.fill"
        case .unavailable: "bolt.slash.fill"
        }
    }

    private init() {
        storeSubscription = store.objectWillChange.sink { [weak self] _ in
            self?.objectWillChange.send()
        }
    }

    func start() async {
        guard !isStarting else { return }
        isStarting = true
        defer { isStarting = false }
        do {
            let configuration = try RuntimeConfiguration.load()
            self.configuration = configuration
            let client = PortfolioClient(baseURL: configuration.backendURL)
            let supervisor = BackendSupervisor(
                client: client,
                repositoryURL: configuration.repositoryURL
            )
            try await supervisor.start()
            self.supervisor = supervisor
            let socketManager = WebSocketManager(client: client)
            self.socketManager = socketManager
            let model = self
            await socketManager.start(
                onMessage: { message in
                    await model.receive(message)
                },
                onError: { error in
                    await model.receive(error)
                }
            )
            store.startFreshnessMonitor()
            runtimeStatus = "Waiting for prices…"
        } catch {
            runtimeStatus = error.localizedDescription
            store.reportError(error)
        }
    }

    private func receive(_ message: PortfolioSocketMessage) {
        store.apply(message)
        runtimeStatus = "Portfolio connected"
    }

    private func receive(_ error: Error) {
        store.reportError(error)
        runtimeStatus = "Reconnecting…"
    }

    func retry() {
        Task {
            await socketManager?.stop()
            socketManager = nil
            supervisor = nil
            await start()
        }
    }

    func toggleMask() {
        store.masked.toggle()
        objectWillChange.send()
    }

    func openPortfolio() {
        let url = configuration?.backendURL.appending(path: "dashboard")
            ?? URL(string: "http://127.0.0.1:8000/dashboard")!
        if let chrome = NSWorkspace.shared.urlForApplication(
            withBundleIdentifier: "com.google.Chrome"
        ) {
            let configuration = NSWorkspace.OpenConfiguration()
            configuration.activates = true
            NSWorkspace.shared.open(
                [url],
                withApplicationAt: chrome,
                configuration: configuration
            )
        } else {
            NSWorkspace.shared.open(url)
        }
    }

    func quit() {
        NSApplication.shared.terminate(nil)
    }

    func stop() async {
        store.stopFreshnessMonitor()
        await socketManager?.stop()
        await supervisor?.stop()
    }
}