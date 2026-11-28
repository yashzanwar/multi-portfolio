import Foundation

public actor PortfolioClient {
    public enum ClientError: Error {
        case invalidResponse
        case incompatibleAPI(String)
        case unsupportedMessage
    }

    private let baseURL: URL
    private let appToken: String?
    private let session: URLSession

    public init(
        baseURL: URL = URL(string: "http://127.0.0.1:8000")!,
        appToken: String? = nil,
        session: URLSession = .shared
    ) {
        self.baseURL = baseURL
        self.appToken = appToken
        self.session = session
    }

    public func health(expectedAPIVersion: String = "v1") async throws -> HealthResponse {
        let request = authorizedRequest(path: "/api/health")
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse, http.statusCode == 200 else {
            throw ClientError.invalidResponse
        }
        let health = try Self.decoder.decode(HealthResponse.self, from: data)
        guard health.ready, health.apiVersion == expectedAPIVersion else {
            throw ClientError.incompatibleAPI(health.apiVersion)
        }
        return health
    }

    public func makeWebSocketTask() -> URLSessionWebSocketTask {
        var request = authorizedRequest(path: "/ws/portfolio", websocket: true)
        request.timeoutInterval = 30
        return session.webSocketTask(with: request)
    }

    public static func decode(message: URLSessionWebSocketTask.Message) throws -> PortfolioSocketMessage {
        let data: Data
        switch message {
        case let .data(value):
            data = value
        case let .string(value):
            guard let encoded = value.data(using: .utf8) else {
                throw ClientError.unsupportedMessage
            }
            data = encoded
        @unknown default:
            throw ClientError.unsupportedMessage
        }
        return try decoder.decode(PortfolioSocketMessage.self, from: data)
    }

    private func authorizedRequest(path: String, websocket: Bool = false) -> URLRequest {
        let scheme = websocket ? "ws" : baseURL.scheme
        var components = URLComponents(url: baseURL, resolvingAgainstBaseURL: false)!
        components.scheme = scheme
        components.path = path
        var request = URLRequest(url: components.url!)
        if let appToken, !appToken.isEmpty {
            request.setValue("Bearer \(appToken)", forHTTPHeaderField: "Authorization")
        }
        return request
    }

    private static let decoder = JSONDecoder()
}