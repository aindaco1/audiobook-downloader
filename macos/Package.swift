// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "M4BFinder", platforms: [.macOS(.v15)],
    dependencies: [
        .package(url: "https://github.com/sparkle-project/Sparkle", exact: "2.10.0")
    ],
    targets: [
        .executableTarget(name: "M4BFinder", dependencies: [
            .product(name: "Sparkle", package: "Sparkle")
        ], path: "Sources", linkerSettings: [
            .unsafeFlags(["-Xlinker", "-rpath", "-Xlinker", "@executable_path/../Frameworks"])
        ]),
        .testTarget(name: "FinderTests", dependencies: ["M4BFinder"], path: "Tests")
    ], swiftLanguageModes: [.v5]
)
