import AppKit
import SwiftUI

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
}

@main
struct JerryMacApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @State private var store = ActivityStore()
    @State private var navigation = Navigation()

    var body: some Scene {
        Window("Jerry", id: "main") {
            ContentView()
                .environment(store)
                .environment(navigation)
                .frame(minWidth: 960, minHeight: 560)
                .task {
                    if SelfCheck.requested { await SelfCheck.run(store: store, navigation: navigation) }
                    store.start()
                }
        }
        .defaultSize(width: 1180, height: 720)

        MenuBarExtra {
            MenuBarContent()
                .environment(store)
                .environment(navigation)
        } label: {
            HStack(spacing: 3) {
                Image(systemName: "j.circle.fill")
                if store.unseenCount > 0 { Text("\(store.unseenCount)") }
            }
        }
        .menuBarExtraStyle(.menu)

        Settings {
            SettingsView().environment(store)
        }
    }
}

/// Lets the menu bar item steer the main window.
@MainActor
@Observable
final class Navigation {
    var sidebar: SidebarItem? = .all
    var submissionID: Int?
}
