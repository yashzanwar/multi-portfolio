import AppKit

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var terminationPending = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        _ = LoginItemManager.shared
        Task { await MenuBarModel.shared.start() }
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard !terminationPending else { return .terminateLater }
        terminationPending = true
        Task {
            await MenuBarModel.shared.stop()
            await MainActor.run {
                sender.reply(toApplicationShouldTerminate: true)
            }
        }
        return .terminateLater
    }
}