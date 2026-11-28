import XCTest
@testable import PortfolioCore

final class FormattingTests: XCTestCase {
    private let summary = PortfolioSummary(
        currentValue: "4284320.50",
        investedValue: "3600000",
        unrealizedPnl: "684320.50",
        pnlPercent: "19.0089",
        dayPnl: "12450.25",
        dayPnlPercent: "0.2914",
        updatedAt: "2026-09-07T05:38:07+00:00"
    )

    func testMenuTitleUsesCompactIndianCurrencyAndBackendPercent() {
        XCTAssertEqual(
            PortfolioFormatting.menuTitle(summary: summary, masked: false),
            "+₹12.45K (+0.29%)"
        )
    }

    func testMaskingHidesAmountAndDirection() {
        XCTAssertEqual(PortfolioFormatting.menuTitle(summary: summary, masked: true), "••••")
    }

    func testLakhAndCroreFormatting() {
        XCTAssertEqual(PortfolioFormatting.compactCurrency("125000"), "₹1.25L")
        XCTAssertEqual(PortfolioFormatting.compactCurrency("12500000"), "₹1.25Cr")
    }

    func testNullDayPnlUsesUnavailableMarker() {
        let unavailable = PortfolioSummary(
            currentValue: "0",
            investedValue: "0",
            unrealizedPnl: "0",
            pnlPercent: nil,
            dayPnl: nil,
            dayPnlPercent: nil,
            updatedAt: "2026-09-07T05:38:07+00:00"
        )
        XCTAssertEqual(
            PortfolioFormatting.menuTitle(summary: unavailable, masked: false),
            "— (—)"
        )
    }
}