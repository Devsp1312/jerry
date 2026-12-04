import SwiftUI

extension EmailStatus {
    var headline: String {
        switch state {
        case "ok": return "Checking the mailbox"
        case "error": return "Cannot read the mailbox"
        case "not_configured": return "Waiting for mailbox details"
        default: return configured ? "Email worker is not running" : "Email is not set up"
        }
    }

    var symbol: String {
        switch state {
        case "ok": return "checkmark.circle.fill"
        case "error": return "exclamationmark.triangle.fill"
        default: return "envelope.badge.shield.half.filled"
        }
    }

    var color: Color {
        switch state {
        case "ok": return .green
        case "error": return .red
        default: return .orange
        }
    }

    var explanation: String {
        switch state {
        case "ok": return "New mail in the folder is turned into saved facts. Nothing from the email is kept."
        case "error": return Self.errorText(lastError)
        case "not_configured":
            return "The worker is running but has no mailbox. Run deploy/macos/setup-email.sh in the jerry folder."
        default:
            return configured
                ? "Start it with deploy/macos/setup-email.sh --install-only."
                : "Run deploy/macos/setup-email.sh in the jerry folder to add the forwarding mailbox."
        }
    }

    static func errorText(_ kind: String?) -> String {
        switch kind {
        case "login_failed": return "The mailbox rejected the login. Use an app password, not the normal password."
        case "network": return "The mailbox server could not be reached."
        case "folder_missing": return "The mailbox folder was not found."
        case "imap_error": return "The mailbox server returned an error."
        default: return "The email worker hit an unexpected error."
        }
    }
}

struct EmailStatusView: View {
    @Environment(ActivityStore.self) private var store

    var body: some View {
        Form {
            if let status = store.emailStatus {
                Section {
                    HStack(spacing: 12) {
                        Image(systemName: status.symbol).font(.largeTitle).foregroundStyle(status.color)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(status.headline).font(.title3.bold())
                            Text(status.explanation).foregroundStyle(.secondary)
                        }
                    }
                }
                Section("Mailbox") {
                    row("Address", status.mailbox)
                    row("Server", status.host)
                    row("Folder", status.folder)
                    row("Checks every", status.pollIntervalS.map { "\($0) seconds" })
                }
                Section("Activity") {
                    row("Last check", status.lastPollAt.map(Fmt.moment))
                    row("Last success", status.lastOkAt.map(Fmt.moment))
                    if let error = status.lastError {
                        row("Last problem", EmailStatus.errorText(error))
                        row("Problem at", status.lastErrorAt.map(Fmt.moment))
                    }
                    if let totals = status.totals {
                        LabeledContent("Emails seen", value: "\(totals.seen ?? 0)")
                        LabeledContent("Saved", value: "\(totals.ingested ?? 0)")
                        LabeledContent("Already known", value: "\(totals.duplicates ?? 0)")
                    }
                }
            } else {
                Section {
                    Text("Email status is not available yet. The Jerry service may be older than this app or unreachable.")
                        .foregroundStyle(.secondary)
                }
            }
        }
        .formStyle(.grouped)
        .navigationSplitViewColumnWidth(min: 420, ideal: 520, max: 760)
        .navigationTitle("Email")
    }

    @ViewBuilder
    private func row(_ label: String, _ value: String?) -> some View {
        if let value, !value.isEmpty { LabeledContent(label, value: value) }
    }
}
