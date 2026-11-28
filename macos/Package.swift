// swift-tools-version: 5.10

import PackageDescription

let package = Package(
    name: "PortfolioMenuBar",
    platforms: [.macOS(.v13)],
    products: [
        .library(name: "PortfolioCore", targets: ["PortfolioCore"]),
        .executable(name: "PortfolioMenuBarApp", targets: ["PortfolioMenuBarApp"]),
    ],
    targets: [
        .target(name: "PortfolioCore"),
        .executableTarget(
            name: "PortfolioMenuBarApp",
            dependencies: ["PortfolioCore"]
        ),
        .testTarget(name: "PortfolioCoreTests", dependencies: ["PortfolioCore"]),
    ]
)