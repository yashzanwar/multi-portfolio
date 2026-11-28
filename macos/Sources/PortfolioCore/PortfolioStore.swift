import Foundation

@MainActor
public final class PortfolioStore: ObservableObject {
    @Published public private(set) var summary: PortfolioSummary?
    @Published public private(set) var feedState: PriceFeedState = .unavailable
    @Published public private(set) var lastError: String?
    @Published public var masked: Bool {
        didSet { defaults.set(masked, forKey: Self.maskedDefaultsKey) }
    }

    public var menuTitle: String {
        PortfolioFormatting.menuTitle(summary: summary, masked: masked)
    }

    private let defaults: UserDefaults
    private var lastUpdate: Date?
    private var freshnessTask: Task<Void, Never>?

    public init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        self.masked = defaults.bool(forKey: Self.maskedDefaultsKey)
    }

    public func apply(_ message: PortfolioSocketMessage, now: Date = Date()) {
        switch message {
        case let .snapshot(value, livePricesConnected):
            summary = value
            lastUpdate = now
            feedState = livePricesConnected ? .live : .cached(lastUpdate: now)
        case let .priceUpdate(value):
            summary = value
            lastUpdate = now
            feedState = .live
        case let .marketDataStatus(connected):
            feedState = connected ? .live : cachedOrUnavailable
        case .ignored:
            break
        }
    }

    public func reportDisconnected() {
        feedState = cachedOrUnavailable
    }

    public func reportError(_ error: Error) {
        lastError = error.localizedDescription
        reportDisconnected()
    }

    public func startFreshnessMonitor(interval: Duration = .seconds(5)) {
        freshnessTask?.cancel()
        freshnessTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: interval)
                guard !Task.isCancelled else { return }
                self?.refreshFreshness()
            }
        }
    }

    public func stopFreshnessMonitor() {
        freshnessTask?.cancel()
        freshnessTask = nil
    }

    public func refreshFreshness(now: Date = Date(), liveThreshold: TimeInterval = 5) {
        guard let lastUpdate else {
            feedState = .unavailable
            return
        }
        if now.timeIntervalSince(lastUpdate) > liveThreshold {
            feedState = .cached(lastUpdate: lastUpdate)
        }
    }

    private var cachedOrUnavailable: PriceFeedState {
        lastUpdate.map(PriceFeedState.cached(lastUpdate:)) ?? .unavailable
    }

    private static let maskedDefaultsKey = "portfolio.valuesMasked"
}