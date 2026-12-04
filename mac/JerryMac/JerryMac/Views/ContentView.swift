import SwiftUI

struct ContentView: View {
    @Environment(ActivityStore.self) private var store
    @Environment(Navigation.self) private var navigation
    @Environment(\.scenePhase) private var scenePhase
    @State private var search = ""
    @State private var questionID: Int?
    @State private var eventID: Int?

    var body: some View {
        @Bindable var navigation = navigation
        NavigationSplitView {
            sidebar(selection: $navigation.sidebar)
        } content: {
            middle(navigation: navigation)
        } detail: {
            detail(navigation: navigation)
        }
        .searchable(text: $search, placement: .toolbar, prompt: "Search merchants, items, notes, status")
        .toolbar { ToolbarItem(placement: .status) { ConnectionBadge() } }
        .navigationTitle("Jerry")
        .onChange(of: navigation.submissionID) { _, id in if let id { store.markSeen(id) } }
    }

    private func sidebar(selection: Binding<SidebarItem?>) -> some View {
        List(selection: selection) {
            Section("Submissions") {
                ForEach(SidebarItem.allCases.filter(\.isActivity)) { item in
                    sidebarRow(item)
                }
            }
            Section("From Jerry") {
                ForEach(SidebarItem.allCases.filter { !$0.isActivity }) { item in
                    sidebarRow(item)
                }
            }
        }
        .navigationSplitViewColumnWidth(min: 190, ideal: 210, max: 260)
    }

    private func sidebarRow(_ item: SidebarItem) -> some View {
        Label(item.title, systemImage: item.symbol)
            .badge(count(for: item))
            .tag(item)
    }

    private func count(for item: SidebarItem) -> Int {
        switch item {
        case .inbox: return store.openQuestions.count
        case .calendar: return store.events.filter { $0.syncState == "pending_write" }.count
        case .email: return 0
        case .all: return store.unseenCount
        default: return 0
        }
    }

    @ViewBuilder
    private func middle(navigation: Navigation) -> some View {
        @Bindable var navigation = navigation
        switch navigation.sidebar ?? .all {
        case .inbox:
            InboxList(search: search, selection: $questionID)
        case .calendar:
            CalendarList(search: search, selection: $eventID)
        case .email:
            EmailStatusView()
        case let filter:
            ActivityList(filter: filter, search: search, selection: $navigation.submissionID)
        }
    }

    @ViewBuilder
    private func detail(navigation: Navigation) -> some View {
        switch navigation.sidebar ?? .all {
        case .inbox:
            if let question = store.openQuestions.first(where: { $0.id == questionID }) {
                QuestionDetail(question: question) { navigation.sidebar = .all; navigation.submissionID = $0 }
            } else {
                EmptyDetail(symbol: "bubble.left.and.text.bubble.right", text: "Select a question")
            }
        case .email:
            EmptyDetail(symbol: "envelope", text: "Email ingestion status is on the left")
        case .calendar:
            if let event = store.events.first(where: { $0.id == eventID }) {
                EventDetail(event: event) { navigation.sidebar = .all; navigation.submissionID = $0 }
            } else {
                EmptyDetail(symbol: "calendar", text: "Select an event")
            }
        default:
            if let submission = store.submission(id: navigation.submissionID) {
                SubmissionDetail(submission: submission)
            } else {
                EmptyDetail(symbol: "tray.full", text: "Select a submission")
            }
        }
    }
}

struct EmptyDetail: View {
    let symbol: String
    let text: String

    var body: some View {
        ContentUnavailableView(text, systemImage: symbol)
    }
}

struct ConnectionBadge: View {
    @Environment(ActivityStore.self) private var store

    var body: some View {
        HStack(spacing: 6) {
            Circle().fill(color).frame(width: 8, height: 8)
            Text(label).font(.caption).foregroundStyle(.secondary)
        }
        .help(help)
    }

    private var color: Color {
        switch store.connection {
        case .connected: return .green
        case .connecting: return .yellow
        default: return .red
        }
    }

    private var label: String {
        switch store.connection {
        case .connected: return "Live"
        case .connecting: return "Connecting"
        case .offline: return "Service unreachable"
        case .unauthorized: return "Token rejected"
        case .noToken: return "No token"
        }
    }

    private var help: String {
        var text: String
        switch store.connection {
        case .offline(let reason): text = "Cannot reach the Jerry service: \(reason)"
        case .unauthorized: text = "The service rejected the token from \(store.tokenSource?.rawValue ?? "its source")."
        case .noToken: text = "No token in jerry.env or the Keychain. Open Settings."
        default:
            text = "Polling \(MacConfig.baseURL.absoluteString) every few seconds."
            if let updated = store.lastUpdated { text += " Updated \(updated.formatted(date: .omitted, time: .standard))." }
        }
        return text
    }
}
