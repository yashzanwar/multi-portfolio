import SwiftUI

@main
struct PortfolioMenuBarApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @StateObject private var model = MenuBarModel.shared

    var body: some Scene {
        MenuBarExtra(model.menuTitle) {
            PopoverView(model: model)
        }
        .menuBarExtraStyle(.window)
    }
}