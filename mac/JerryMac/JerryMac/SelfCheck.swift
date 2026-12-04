import AppKit
import SwiftUI

/// `Jerry --self-check [--snapshot out.png]` refreshes once, prints what the app would show
/// (never the token) and exits. Used to verify an install without needing to see the window.
@MainActor
enum SelfCheck {
    static var requested: Bool { CommandLine.arguments.contains("--self-check") }

    static func run(store: ActivityStore, navigation: Navigation) async {
        await store.refresh()
        print("connection: \(store.connection)")
        print("token source: \(store.tokenSource?.rawValue ?? "none")")
        print("legacy service: \(store.legacyService)")
        print("submissions: \(store.submissions.count), open questions: \(store.openQuestions.count), events: \(store.events.count)")
        for item in store.submissions.prefix(10) {
            print("- #\(item.id) [\(item.statusLabel)] \(item.title) | \(item.subtitle) | \(Fmt.moment(item.submittedAt))")
        }
        if let index = CommandLine.arguments.firstIndex(of: "--snapshot"),
           CommandLine.arguments.indices.contains(index + 1) {
            navigation.submissionID = store.submissions.first { $0.kind == .stored }?.id ?? store.submissions.first?.id
            let view = ContentView()
                .environment(store)
                .environment(navigation)
            let host = NSHostingView(rootView: view)
            let window = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 1180, height: 720),
                styleMask: [.titled, .resizable], backing: .buffered, defer: false)
            window.contentView = host
            window.orderBack(nil)
            host.layoutSubtreeIfNeeded()
            try? await Task.sleep(for: .seconds(1.5))
            host.layoutSubtreeIfNeeded()
            if let rep = host.bitmapImageRepForCachingDisplay(in: host.bounds) {
                host.cacheDisplay(in: host.bounds, to: rep)
                try? rep.representation(using: .png, properties: [:])?
                    .write(to: URL(fileURLWithPath: CommandLine.arguments[index + 1]))
                print("snapshot written")
            }
        }
        exit(store.connection == .connected ? 0 : 1)
    }
}
