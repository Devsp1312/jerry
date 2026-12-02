import SwiftUI

struct SettingsView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var address = ""
    @State private var token = ""
    @State private var status: String?
    @State private var testing = false

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("https://your-mac.tailnet.ts.net", text: $address)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    SecureField(model.hasToken ? "Token saved (enter a new one to replace)" : "Bearer token", text: $token)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                } header: {
                    Text("Mac service")
                } footer: {
                    Text("Use the HTTPS address printed by `tailscale serve` on the Mac. The token is stored in this iPhone's Keychain and is never written to the app's files.")
                }
                Section {
                    Button {
                        Task { await save(test: true) }
                    } label: {
                        HStack { Text("Save and test connection"); if testing { Spacer(); ProgressView() } }
                    }
                    .disabled(testing)
                    if let status { Text(status).font(.footnote) }
                }
                Section("Offline copy") {
                    LabeledContent("Facts cached", value: "\(model.cachedCount)")
                    LabeledContent("Last synced", value: model.lastSync?.formatted(.relative(presentation: .named)) ?? "never")
                    if let note = model.syncNote { Text(note).font(.footnote).foregroundStyle(.orange) }
                    Button("Sync now") { Task { await model.syncCache() } }.disabled(model.syncing)
                    Button("Clear offline copy", role: .destructive) { model.clearCache() }
                }
                if model.hasToken {
                    Section {
                        Button("Remove saved token", role: .destructive) { model.forgetToken() }
                    }
                }
            }
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
            .onAppear { address = model.baseURLString }
        }
    }

    private func save(test: Bool) async {
        do {
            try model.saveConnection(baseURL: address, token: token.isEmpty ? nil : token)
            token = ""
        } catch {
            status = error.localizedDescription
            return
        }
        testing = true
        status = await model.testConnection()
        testing = false
        if model.isConfigured { await model.syncCache() }
    }
}
