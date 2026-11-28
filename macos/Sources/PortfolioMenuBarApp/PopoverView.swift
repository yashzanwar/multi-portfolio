import SwiftUI
import PortfolioCore

struct PopoverView: View {
    @ObservedObject var model: MenuBarModel
    @StateObject private var loginItem = LoginItemManager.shared

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            header
            Divider()
            metrics
            Divider()
            controls
            actions
        }
        .padding(16)
        .frame(width: 330)
    }

    private var header: some View {
        HStack(alignment: .top) {
            VStack(alignment: .leading, spacing: 4) {
                Text("Portfolio")
                    .font(.title2.weight(.semibold))
                Label(model.feedLabel, systemImage: model.feedSystemImage)
                    .font(.caption)
                    .foregroundStyle(feedColor)
            }
            Spacer()
            Button(action: model.toggleMask) {
                Image(systemName: model.store.masked ? "eye.slash" : "eye")
            }
            .buttonStyle(.borderless)
            .help(model.store.masked ? "Show portfolio values" : "Hide portfolio values")
        }
    }

    private var metrics: some View {
        Grid(alignment: .leading, horizontalSpacing: 18, verticalSpacing: 14) {
            GridRow {
                metric("Portfolio value", model.store.summary?.currentValue)
                metric("Invested", model.store.summary?.investedValue)
            }
            GridRow {
                pnlMetric(
                    "Total P&L",
                    value: model.store.summary?.unrealizedPnl,
                    percent: model.store.summary?.pnlPercent
                )
                pnlMetric(
                    "Day P&L",
                    value: model.store.summary?.dayPnl,
                    percent: model.store.summary?.dayPnlPercent
                )
            }
        }
    }

    private var controls: some View {
        VStack(alignment: .leading, spacing: 8) {
            Toggle("Mask values", isOn: Binding(
                get: { model.store.masked },
                set: { _ in model.toggleMask() }
            ))
            Toggle("Launch at login", isOn: $loginItem.enabled)
            if let error = loginItem.lastError {
                Text(error).font(.caption).foregroundStyle(.red)
            }
            if let error = model.store.lastError {
                Text(error).font(.caption).foregroundStyle(.secondary).lineLimit(2)
            }
        }
        .font(.callout)
    }

    private var actions: some View {
        HStack {
            Button("Open Portfolio", systemImage: "safari", action: model.openPortfolio)
                .buttonStyle(.borderedProminent)
            Button("Retry", systemImage: "arrow.clockwise", action: model.retry)
                .disabled(model.isStarting)
            Spacer()
            Button("Quit", action: model.quit)
        }
    }

    private func metric(_ title: String, _ value: String?) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title).font(.caption).foregroundStyle(.secondary)
            Text(masked(PortfolioFormatting.compactCurrency(value)))
                .font(.headline.monospacedDigit())
        }
    }

    private func pnlMetric(_ title: String, value: String?, percent: String?) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title).font(.caption).foregroundStyle(.secondary)
            Text(masked(PortfolioFormatting.signedCompactCurrency(value)))
                .font(.headline.monospacedDigit())
                .foregroundStyle(model.store.masked ? .primary : pnlColor(value))
            Text(masked(PortfolioFormatting.percent(percent)))
                .font(.caption.monospacedDigit())
                .foregroundStyle(model.store.masked ? .secondary : pnlColor(value))
        }
    }

    private func masked(_ value: String) -> String {
        model.store.masked ? "••••" : value
    }

    private func pnlColor(_ value: String?) -> Color {
        guard let amount = PortfolioFormatting.decimal(value) else { return .secondary }
        return amount > 0 ? .green : amount < 0 ? .red : .secondary
    }

    private var feedColor: Color {
        switch model.store.feedState {
        case .live: .green
        case .cached: .orange
        case .unavailable: .secondary
        }
    }
}