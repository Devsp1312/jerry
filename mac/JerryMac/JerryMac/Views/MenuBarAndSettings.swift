import AppKit
import SwiftUI

struct MenuBarContent: View {
    @Environment(ActivityStore.self) private var store
    @Environment(Navigation.self) private var navigation
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        Text(statusLine)
        Divider()
        ForEach(store.submissions.prefix(5)) { submission in
            Button("\(submission.statusLabel): \(submission.title)") { show(submission.id) }
        }
        if store.submissions.isEmpty { Text("No submissions yet") }
        Divider()
        Button("Open Jerry") { show(nil) }.keyboardShortcut("o")
        Button("Mark all as seen") { store.markAllSeen() }
        SettingsLink { Text("Settings…") }
        Divider()
        Button("Quit Jerry") { NSApp.terminate(nil) }.keyboardShortcut("q")
    }

    private var statusLine: String {
        switch store.connection {
        case .connected: return store.unseenCount > 0 ? "\(store.unseenCount) new" : "Live · up to date"
        case .connecting: return "Connecting…"
        case .offline: return "Service unreachable"
        case .unauthorized: return "Token rejected"
        case .noToken: return "No token"
        }
    }

    private func show(_ id: Int?) {
        if let id {
            navigation.sidebar = .all
            navigation.submissionID = id
        }
        openWindow(id: "main")
        NSApp.activate(ignoringOtherApps: true)
    }
}

struct SettingsView: View {
    @Environment(ActivityStore.self) private var store
    @AppStorage(MacConfig.baseURLKey) private var baseURL = MacConfig.defaultBaseURL
    @State private var pastedToken = ""
    @State private var message: String?

    var body: some View {
        Form {
            Section("Service") {
                TextField("Address", text: $baseURL, prompt: Text(MacConfig.defaultBaseURL))
                Text("The local Jerry service. Leave this as is unless the port changed.")
                    .font(.footnote).foregroundStyle(.secondary)
            }
            Section("Token") {
                LabeledContent("Using", value: store.tokenSource?.rawValue ?? "none found")
                Text("Jerry reads the token from \(MacConfig.envFileURL.path), then from the Keychain. It is never stored in the app.")
                    .font(.footnote).foregroundStyle(.secondary)
                SecureField("Token for the Keychain (only if there is no jerry.env)", text: $pastedToken)
                HStack {
                    Button("Save to Keychain") {
                        let store = KeychainTokenStore(service: MacConfig.keychainService, account: "api-token")
                        do {
                            try store.saveToken(pastedToken.trimmingCharacters(in: .whitespacesAndNewlines))
                            pastedToken = ""
                            message = "Saved."
                        } catch {
                            message = error.localizedDescription
                        }
                    }
                    .disabled(pastedToken.isEmpty)
                    if let message { Text(message).foregroundStyle(.secondary) }
                }
            }
        }
        .formStyle(.grouped)
        .frame(width: 520)
        .padding()
    }
}
