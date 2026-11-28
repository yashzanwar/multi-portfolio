import Foundation

public enum PortfolioFormatting {
    private static let indianCurrency: NumberFormatter = {
        let formatter = NumberFormatter()
        formatter.locale = Locale(identifier: "en_IN")
        formatter.numberStyle = .currency
        formatter.currencyCode = "INR"
        formatter.maximumFractionDigits = 2
        formatter.minimumFractionDigits = 0
        return formatter
    }()

    public static func decimal(_ value: String?) -> Decimal? {
        guard let value else { return nil }
        return Decimal(string: value, locale: Locale(identifier: "en_US_POSIX"))
    }

    public static func compactCurrency(_ value: String?) -> String {
        guard let amount = decimal(value) else { return "—" }
        let absolute = amount.magnitude
        let divisor: Decimal
        let suffix: String
        if absolute >= 10_000_000 {
            divisor = 10_000_000
            suffix = "Cr"
        } else if absolute >= 100_000 {
            divisor = 100_000
            suffix = "L"
        } else if absolute >= 1_000 {
            divisor = 1_000
            suffix = "K"
        } else {
            divisor = 1
            suffix = ""
        }
        let scaled = amount / divisor
        return currency(scaled) + suffix
    }

    public static func signedCompactCurrency(_ value: String?) -> String {
        guard let amount = decimal(value) else { return "—" }
        let sign = amount >= 0 ? "+" : "-"
        return sign + compactCurrency(NSDecimalNumber(decimal: amount.magnitude).stringValue)
    }

    public static func percent(_ value: String?) -> String {
        guard let amount = decimal(value) else { return "—" }
        let sign = amount >= 0 ? "+" : ""
        return sign + decimalString(amount, maximumFractionDigits: 2) + "%"
    }

    public static func menuTitle(summary: PortfolioSummary?, masked: Bool) -> String {
        if masked { return "••••" }
        guard let summary else { return "Portfolio —" }
        return "\(signedCompactCurrency(summary.dayPnl)) (\(percent(summary.dayPnlPercent)))"
    }

    public static func currency(_ amount: Decimal) -> String {
        indianCurrency.string(from: NSDecimalNumber(decimal: amount)) ?? "—"
    }

    private static func decimalString(
        _ amount: Decimal,
        maximumFractionDigits: Int
    ) -> String {
        let formatter = NumberFormatter()
        formatter.locale = Locale(identifier: "en_IN")
        formatter.numberStyle = .decimal
        formatter.minimumFractionDigits = 0
        formatter.maximumFractionDigits = maximumFractionDigits
        return formatter.string(from: NSDecimalNumber(decimal: amount)) ?? "—"
    }
}