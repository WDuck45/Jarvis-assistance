// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "JarvisHUD",
    platforms: [
        .macOS(.v14)
    ],
    products: [
        .executable(name: "JarvisHUD", targets: ["JarvisHUD"])
    ],
    targets: [
        .executableTarget(
            name: "JarvisHUD",
            path: "Sources/JarvisHUD",
            linkerSettings: [
                .linkedFramework("Carbon"),
                .linkedFramework("AppKit"),
                .linkedFramework("SwiftUI")
            ]
        )
    ]
)
