import SwiftUI

struct RootView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.scenePhase) private var scenePhase
    @State private var showSettings = false

    var body: some View {
        TabView {
            NavigationStack { ChatView(showSettings: $showSettings) }
                .tabItem { Label("Chat", systemImage: "bubble.left.and.bubble.right") }
            NavigationStack { InboxView(showSettings: $showSettings) }
                .tabItem { Label("Inbox", systemImage: "tray") }
                .badge(model.questions.count + model.proposals.count)
            NavigationStack { SearchView(showSettings: $showSettings) }
                .tabItem { Label("Search", systemImage: "magnifyingglass") }
        }
        .sheet(isPresented: $showSettings) { SettingsView() }
        .task {
            if !model.isConfigured { showSettings = true }
            await model.refreshInbox()
            await model.syncCache()
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                Task {
                    await model.refreshInbox()
                    await model.syncCache()
                }
            }
        }
    }
}

struct OfflineBanner: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        if model.isOffline {
            HStack(spacing: 8) {
                Image(systemName: "wifi.slash")
                Text(label)
                Spacer()
            }
            .font(.footnote.weight(.medium))
            .padding(10)
            .frame(maxWidth: .infinity)
            .background(.orange.opacity(0.18))
        }
    }

    private var label: String {
        if let last = model.lastSync {
            return "Offline — last 6 months (synced \(last.formatted(.relative(presentation: .named))))"
        }
        return "Offline — nothing cached yet"
    }
}

struct SettingsButton: ToolbarContent {
    @Binding var showSettings: Bool
    var body: some ToolbarContent {
        ToolbarItem(placement: .topBarTrailing) {
            Button { showSettings = true } label: { Image(systemName: "gearshape") }
                .accessibilityLabel("Settings")
        }
    }
}
