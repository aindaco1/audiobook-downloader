// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "M4BFinder", platforms: [.macOS(.v15)],
    dependencies: [
        .package(path: "../shared/dust-wave-platform/desktop")
    ],
    targets: [
        .executableTarget(name: "M4BFinder", dependencies: [
            .product(name: "DustWaveUpdates", package: "desktop")
        ], path: "Sources", linkerSettings: [
            .unsafeFlags(["-Xlinker", "-rpath", "-Xlinker", "@executable_path/../Frameworks"])
        ]),
        .testTarget(name: "FinderTests", dependencies: ["M4BFinder"], path: "Tests")
    ], swiftLanguageModes: [.v5]
)
