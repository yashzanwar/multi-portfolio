import ServiceManagement

@MainActor
final class LoginItemManager: ObservableObject {
    static let shared = LoginItemManager()

    @Published var enabled: Bool {
        didSet {
            guard enabled != oldValue else { return }
            defaults.set(enabled, forKey: Self.preferenceKey)
            do {
                if enabled {
                    try SMAppService.mainApp.register()
                } else {
                    try SMAppService.mainApp.unregister()
                }
                lastError = nil
            } catch {
                lastError = error.localizedDescription
                enabled = oldValue
            }
        }
    }
    @Published private(set) var lastError: String?
    private let defaults: UserDefaults

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        let service = SMAppService.mainApp
        let hasPreference = defaults.object(forKey: Self.preferenceKey) != nil
        let desired = hasPreference ? defaults.bool(forKey: Self.preferenceKey) : true
        if !hasPreference {
            defaults.set(desired, forKey: Self.preferenceKey)
        }
        var registrationError: String?
        if desired, service.status == .notRegistered {
            do {
                try service.register()
            } catch {
                registrationError = error.localizedDescription
            }
        }
        enabled = service.status == .enabled
        lastError = registrationError
    }

    private static let preferenceKey = "portfolio.launchAtLogin"
}