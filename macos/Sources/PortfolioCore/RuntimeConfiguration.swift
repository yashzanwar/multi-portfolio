import Foundation

public struct RuntimeConfiguration: Codable, Equatable, Sendable {
    public let repositoryPath: String
    public let baseURL: String
    public let apiVersion: String

    enum CodingKeys: String, CodingKey {
        case repositoryPath = "repository_path"
        case baseURL = "base_url"
        case apiVersion = "api_version"
    }

    public var repositoryURL: URL {
        URL(fileURLWithPath: repositoryPath, isDirectory: true)
    }

    public var backendURL: URL {
        URL(string: baseURL)!
    }

    public static func load() throws -> RuntimeConfiguration {
        if let override = ProcessInfo.processInfo.environment["PORTFOLIO_RUNTIME_CONFIG"] {
            return try decode(URL(fileURLWithPath: override))
        }
        let support = FileManager.default.urls(
            for: .applicationSupportDirectory,
            in: .userDomainMask
        )[0]
        return try decode(support.appending(path: "Portfolio/runtime.json"))
    }

    private static func decode(_ url: URL) throws -> RuntimeConfiguration {
        try JSONDecoder().decode(RuntimeConfiguration.self, from: Data(contentsOf: url))
    }
}