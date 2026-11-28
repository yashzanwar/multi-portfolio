import Foundation
import XCTest
@testable import PortfolioCore

@MainActor
final class PortfolioStoreTests: XCTestCase {
    private var summary: PortfolioSummary {
        PortfolioSummary(
            currentValue: "100000",
            investedValue: "90000",
            unrealizedPnl: "10000",
            pnlPercent: "11.11",
            dayPnl: "500",
            dayPnlPercent: "0.50",
            updatedAt: "2026-09-07T05:38:07+00:00"
        )
    }

    func testSnapshotSetsLiveAndPriceUpdateRefreshesSummary() {
        let defaults = UserDefaults(suiteName: UUID().uuidString)!
        let store = PortfolioStore(defaults: defaults)
        let now = Date(timeIntervalSince1970: 100)

        store.apply(.snapshot(summary: summary, livePricesConnected: true), now: now)

        XCTAssertEqual(store.feedState, .live)
        XCTAssertEqual(store.menuTitle, "+₹500 (+0.5%)")
    }

    func testDisconnectKeepsCachedValues() {
        let store = PortfolioStore(defaults: UserDefaults(suiteName: UUID().uuidString)!)
        let now = Date(timeIntervalSince1970: 100)
        store.apply(.snapshot(summary: summary, livePricesConnected: true), now: now)

        store.reportDisconnected()

        XCTAssertEqual(store.feedState, .cached(lastUpdate: now))
        XCTAssertEqual(store.summary, summary)
    }

    func testMaskingPersists() {
        let suite = UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        let store = PortfolioStore(defaults: defaults)
        store.masked = true

        let restored = PortfolioStore(defaults: defaults)

        XCTAssertTrue(restored.masked)
        XCTAssertEqual(restored.menuTitle, "••••")
    }
}