import SwiftUI

struct ActivityList: View {
    @Environment(ActivityStore.self) private var store
    let filter: SidebarItem
    let search: String
    @Binding var selection: Int?

    private var rows: [Submission] {
        let tokens = search.lowercased().split(separator: " ").map(String.init)
        return store.submissions.filter { submission in
            guard filter.includes(submission) else { return false }
            if tokens.isEmpty { return true }
            let haystack = submission.searchText
            return tokens.allSatisfy { haystack.contains($0) }
        }
    }

    var body: some View {
        let rows = rows
        Group {
            if rows.isEmpty {
                emptyState
            } else {
                List(rows, selection: $selection) { submission in
                    ActivityRow(submission: submission, unseen: store.isUnseen(submission))
                        .tag(submission.id)
                }
            }
        }
        .navigationSplitViewColumnWidth(min: 300, ideal: 380, max: 520)
        .navigationTitle(filter.title)
        .navigationSubtitle("\(rows.count) shown")
    }

    @ViewBuilder
    private var emptyState: some View {
        if !search.isEmpty {
            ContentUnavailableView.search(text: search)
        } else if store.connection == .connected {
            ContentUnavailableView(
                "Nothing here yet", systemImage: "tray",
                description: Text("Anything you send from the iPhone shows up here within a few seconds."))
        } else {
            ContentUnavailableView(
                "Waiting for the service", systemImage: "bolt.horizontal.circle",
                description: Text("Check the status at the top of the window."))
        }
    }
}

struct ActivityRow: View {
    let submission: Submission
    let unseen: Bool

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: submission.statusSymbol)
                .foregroundStyle(submission.statusColor)
                .font(.title3)
                .frame(width: 24)
            VStack(alignment: .leading, spacing: 3) {
                HStack {
                    Text(submission.title).font(.headline).lineLimit(1)
                    Spacer(minLength: 4)
                    if unseen { Circle().fill(.blue).frame(width: 8, height: 8) }
                }
                if !submission.subtitle.isEmpty {
                    Text(submission.subtitle).font(.subheadline).foregroundStyle(.secondary).lineLimit(2)
                }
                HStack(spacing: 6) {
                    Text(Fmt.moment(submission.submittedAt))
                    Text("·")
                    Text(submission.statusLabel).foregroundStyle(submission.statusColor)
                    Text("·")
                    Text(submission.sourceLabel)
                }
                .font(.caption)
                .foregroundStyle(.tertiary)
            }
        }
        .padding(.vertical, 4)
    }
}
