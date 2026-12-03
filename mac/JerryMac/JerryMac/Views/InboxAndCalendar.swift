import SwiftUI

struct InboxList: View {
    @Environment(ActivityStore.self) private var store
    let search: String
    @Binding var selection: Int?

    private var rows: [InboxQuestion] {
        let tokens = search.lowercased().split(separator: " ").map(String.init)
        return store.openQuestions.filter { question in
            let haystack = [question.prompt, question.recordMerchant, question.suggestedValue, question.fieldPath]
                .compactMap { $0 }.joined(separator: " ").lowercased()
            return tokens.allSatisfy { haystack.contains($0) }
        }
    }

    var body: some View {
        Group {
            if rows.isEmpty {
                ContentUnavailableView(
                    search.isEmpty ? "Inbox is clear" : "No matches",
                    systemImage: "checkmark.bubble",
                    description: Text(search.isEmpty ? "Jerry has no open questions for you." : ""))
            } else {
                List(rows, selection: $selection) { question in
                    VStack(alignment: .leading, spacing: 3) {
                        Text(question.prompt).font(.headline).lineLimit(2)
                        Text([question.recordMerchant, Fmt.day(question.recordOccurredDate)]
                            .compactMap { $0 }.joined(separator: " · "))
                            .font(.subheadline).foregroundStyle(.secondary)
                    }
                    .padding(.vertical, 3)
                    .tag(question.id)
                }
            }
        }
        .navigationSplitViewColumnWidth(min: 300, ideal: 380, max: 520)
        .navigationTitle("Inbox")
        .navigationSubtitle("\(rows.count) open")
    }
}

struct QuestionDetail: View {
    @Environment(ActivityStore.self) private var store
    let question: InboxQuestion
    let openSubmission: (Int) -> Void

    var body: some View {
        Form {
            Section {
                Text(question.prompt).font(.title3.bold())
                LabeledContent("About", value: question.recordMerchant ?? "Record #\(question.recordId)")
                if let date = Fmt.day(question.recordOccurredDate) { LabeledContent("Purchased", value: date) }
                LabeledContent("Field", value: question.fieldPath.humanized)
                if let suggestion = question.suggestedValue { LabeledContent("Suggested", value: suggestion) }
                LabeledContent("Asked", value: Fmt.moment(question.createdAt))
            }
            Section {
                Text("Answer on the iPhone. This window only shows what Jerry is asking.")
                    .font(.footnote).foregroundStyle(.secondary)
                if let submission = store.submission(forRecord: question.recordId) {
                    Button("Show the submission") { openSubmission(submission.id) }
                }
            }
        }
        .formStyle(.grouped)
        .navigationTitle("Question")
    }
}

struct CalendarList: View {
    @Environment(ActivityStore.self) private var store
    let search: String
    @Binding var selection: Int?

    private var rows: [CalendarProposal] {
        let tokens = search.lowercased().split(separator: " ").map(String.init)
        return store.events.filter { event in
            let haystack = [event.title, event.recordMerchant, event.eventType, event.syncState]
                .compactMap { $0 }.joined(separator: " ").lowercased()
            return tokens.allSatisfy { haystack.contains($0) }
        }
    }

    var body: some View {
        Group {
            if rows.isEmpty {
                ContentUnavailableView(
                    search.isEmpty ? "No calendar events" : "No matches", systemImage: "calendar",
                    description: Text(search.isEmpty ? "Deliveries, return deadlines and warranty dates appear here." : ""))
            } else {
                List(rows, selection: $selection) { event in
                    HStack(spacing: 10) {
                        Image(systemName: Self.symbol(event.eventType)).frame(width: 24).foregroundStyle(.tint)
                        VStack(alignment: .leading, spacing: 3) {
                            Text(event.title).font(.headline).lineLimit(1)
                            Text("\(Fmt.day(event.startAt) ?? event.startAt) · \(event.syncState.humanized)")
                                .font(.subheadline).foregroundStyle(.secondary)
                        }
                    }
                    .padding(.vertical, 3)
                    .tag(event.id)
                }
            }
        }
        .navigationSplitViewColumnWidth(min: 300, ideal: 380, max: 520)
        .navigationTitle("Calendar")
        .navigationSubtitle("\(rows.count) events")
    }

    static func symbol(_ type: String) -> String {
        switch type {
        case "delivery": return "shippingbox"
        case "return_deadline": return "arrow.uturn.backward.circle"
        case "warranty_expiry": return "shield.lefthalf.filled"
        default: return "calendar"
        }
    }
}

struct EventDetail: View {
    @Environment(ActivityStore.self) private var store
    let event: CalendarProposal
    let openSubmission: (Int) -> Void

    var body: some View {
        Form {
            Section {
                Text(event.title).font(.title3.bold())
                LabeledContent("Type", value: event.eventType.humanized)
                LabeledContent("Date", value: Fmt.day(event.startAt) ?? event.startAt)
                LabeledContent("State", value: event.syncState == "pending_write" ? "Waiting for the iPhone" : event.syncState.humanized)
                if let merchant = event.recordMerchant { LabeledContent("From", value: merchant) }
            }
            Section {
                Text("Events are added to Calendar only after you tap Add to Calendar on the iPhone.")
                    .font(.footnote).foregroundStyle(.secondary)
                if let submission = store.submission(forRecord: event.recordId) {
                    Button("Show the submission") { openSubmission(submission.id) }
                }
            }
        }
        .formStyle(.grouped)
        .navigationTitle("Event")
    }
}
