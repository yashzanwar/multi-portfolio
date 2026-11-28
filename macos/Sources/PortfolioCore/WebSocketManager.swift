import Foundation

public actor WebSocketManager {
    public typealias MessageHandler = @Sendable (PortfolioSocketMessage) async -> Void
    public typealias ErrorHandler = @Sendable (Error) async -> Void

    private let client: PortfolioClient
    private var socket: URLSessionWebSocketTask?
    private var runTask: Task<Void, Never>?
    private var stopped = true

    public init(client: PortfolioClient) {
        self.client = client
    }

    public func start(
        onMessage: @escaping MessageHandler,
        onError: @escaping ErrorHandler
    ) {
        guard runTask == nil else { return }
        stopped = false
        runTask = Task {
            var retry = Duration.seconds(1)
            while !Task.isCancelled, !stopped {
                do {
                    try await connectAndReceive(onMessage: onMessage)
                    retry = .seconds(1)
                } catch is CancellationError {
                    return
                } catch {
                    await onError(error)
                    try? await Task.sleep(for: retry)
                    retry = min(retry * 2, .seconds(30))
                }
            }
        }
    }

    public func stop() {
        stopped = true
        runTask?.cancel()
        runTask = nil
        socket?.cancel(with: .goingAway, reason: nil)
        socket = nil
    }

    private func connectAndReceive(onMessage: @escaping MessageHandler) async throws {
        let task = await client.makeWebSocketTask()
        socket = task
        task.resume()
        defer {
            task.cancel(with: .goingAway, reason: nil)
            socket = nil
        }
        while !Task.isCancelled, !stopped {
            let rawMessage = try await task.receive()
            let message = try PortfolioClient.decode(message: rawMessage)
            await onMessage(message)
        }
    }
}