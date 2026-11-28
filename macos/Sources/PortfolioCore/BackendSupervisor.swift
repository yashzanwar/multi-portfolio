import Foundation

public actor BackendSupervisor {
    public enum SupervisorError: LocalizedError {
        case runtimeNotFound(URL)
        case incompatibleBackend
        case startupFailed

        public var errorDescription: String? {
            switch self {
            case let .runtimeNotFound(url):
                "Portfolio runtime not found at \(url.path). Reinstall the menu app."
            case .incompatibleBackend:
                "Port 8000 is occupied by an incompatible service."
            case .startupFailed:
                "Portfolio backend did not become ready."
            }
        }
    }

    public enum State: Equatable, Sendable {
        case stopped
        case adopted
        case runningOwned
    }

    public private(set) var state: State = .stopped
    private let client: PortfolioClient
    private let repositoryURL: URL
    private var process: Process?

    public init(client: PortfolioClient, repositoryURL: URL) {
        self.client = client
        self.repositoryURL = repositoryURL
    }

    public func start(environment: [String: String] = [:]) async throws {
        if let health = try? await client.health(), health.ready {
            state = .adopted
            return
        }
        let pythonURL = repositoryURL.appending(path: "backend/.venv/bin/python")
        guard FileManager.default.isExecutableFile(atPath: pythonURL.path) else {
            throw SupervisorError.runtimeNotFound(pythonURL)
        }
        let child = Process()
        child.executableURL = pythonURL
        child.currentDirectoryURL = repositoryURL
        child.arguments = [
            "-m", "uvicorn", "app.main:app",
            "--host", "127.0.0.1",
            "--port", "8000",
        ]
        child.environment = ProcessInfo.processInfo.environment.merging(environment) { _, new in new }
        try child.run()
        process = child
        for delay in [100, 200, 400, 800, 1_600, 2_000] {
            if (try? await client.health())?.ready == true {
                state = .runningOwned
                return
            }
            try await Task.sleep(for: .milliseconds(delay))
        }
        child.terminate()
        process = nil
        throw SupervisorError.startupFailed
    }

    public func stop() async {
        guard state == .runningOwned, let process else {
            state = .stopped
            return
        }
        process.terminate()
        let deadline = ContinuousClock.now + .seconds(5)
        while process.isRunning, ContinuousClock.now < deadline {
            try? await Task.sleep(for: .milliseconds(100))
        }
        if process.isRunning {
            kill(process.processIdentifier, SIGKILL)
        }
        self.process = nil
        state = .stopped
    }
}