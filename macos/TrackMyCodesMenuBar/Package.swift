// swift-tools-version: 6.0

import PackageDescription

let package = Package(
    name: "TrackMyCodesMenuBar",
    platforms: [
        .macOS(.v13)
    ],
    products: [
        .executable(name: "TrackMyCodesMenuBar", targets: ["TrackMyCodesMenuBar"])
    ],
    targets: [
        .executableTarget(
            name: "TrackMyCodesMenuBar",
            path: "Sources"
        )
    ]
)
