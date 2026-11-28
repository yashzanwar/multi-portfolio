import Foundation
import XCTest
@testable import PortfolioCore

final class ModelsTests: XCTestCase {
    private let summaryJSON = """
    {
      "current_value": "4284320.50",
      "invested_value": "3600000",
      "unrealized_pnl": "684320.50",
      "pnl_percent": "19.0089",
      "day_pnl": "12450.25",
      "day_pnl_percent": "0.2914",
      "updated_at": "2026-09-07T05:38:07+00:00"
    }
    """

    func testDecodesSnapshotWithCompleteSummary() throws {
        let json = """
        {
          "type": "snapshot",
          "live_prices_connected": true,
          "summary": \(summaryJSON)
        }
        """
        let message = try JSONDecoder().decode(
            PortfolioSocketMessage.self,
            from: Data(json.utf8)
        )
        guard case let .snapshot(summary, connected) = message else {
            return XCTFail("Expected snapshot")
        }
        XCTAssertTrue(connected)
        XCTAssertEqual(summary.dayPnl, "12450.25")
        XCTAssertEqual(summary.dayPnlPercent, "0.2914")
        XCTAssertEqual(summary.investedValue, "3600000")
    }

    func testUnknownSocketMessageIsIgnored() throws {
        let message = try JSONDecoder().decode(
            PortfolioSocketMessage.self,
            from: Data(#"{"type":"position_price_update"}"#.utf8)
        )
        XCTAssertEqual(message, .ignored)
    }

    func testDecodesRealHealthTimestampWithFractionalSeconds() throws {
        let json = #"{"status":"ok","ready":true,"version":"0.1.0","api_version":"v1","timestamp":"2026-09-07T07:44:55.746866Z"}"#

        let health = try JSONDecoder().decode(HealthResponse.self, from: Data(json.utf8))

        XCTAssertTrue(health.ready)
        XCTAssertEqual(health.apiVersion, "v1")
        XCTAssertEqual(health.timestamp, "2026-09-07T07:44:55.746866Z")
    }
}