import Foundation

public struct PortfolioSummary: Codable, Equatable, Sendable {
    public let currentValue: String
    public let investedValue: String
    public let unrealizedPnl: String
    public let pnlPercent: String?
    public let dayPnl: String?
    public let dayPnlPercent: String?
    public let updatedAt: String

    enum CodingKeys: String, CodingKey {
        case currentValue = "current_value"
        case investedValue = "invested_value"
        case unrealizedPnl = "unrealized_pnl"
        case pnlPercent = "pnl_percent"
        case dayPnl = "day_pnl"
        case dayPnlPercent = "day_pnl_percent"
        case updatedAt = "updated_at"
    }
}

public struct HealthResponse: Codable, Equatable, Sendable {
    public let status: String
    public let ready: Bool
    public let version: String
    public let apiVersion: String
    public let timestamp: String

    enum CodingKeys: String, CodingKey {
        case status, ready, version, timestamp
        case apiVersion = "api_version"
    }
}

public enum PortfolioSocketMessage: Equatable, Sendable {
    case snapshot(summary: PortfolioSummary, livePricesConnected: Bool)
    case priceUpdate(summary: PortfolioSummary)
    case marketDataStatus(connected: Bool)
    case ignored
}

extension PortfolioSocketMessage: Decodable {
    private enum CodingKeys: String, CodingKey {
        case type, summary, connected
        case livePricesConnected = "live_prices_connected"
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        switch try container.decode(String.self, forKey: .type) {
        case "snapshot":
            self = .snapshot(
                summary: try container.decode(PortfolioSummary.self, forKey: .summary),
                livePricesConnected: try container.decode(Bool.self, forKey: .livePricesConnected)
            )
        case "price_update":
            self = .priceUpdate(
                summary: try container.decode(PortfolioSummary.self, forKey: .summary)
            )
        case "market_data_status":
            self = .marketDataStatus(
                connected: try container.decode(Bool.self, forKey: .connected)
            )
        default:
            self = .ignored
        }
    }
}

public enum PriceFeedState: Equatable, Sendable {
    case live
    case cached(lastUpdate: Date)
    case unavailable
}