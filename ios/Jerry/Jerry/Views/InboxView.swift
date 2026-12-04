import SwiftUI

struct InboxView: View {
    @Environment(AppModel.self) private var model
    @Binding var showSettings: Bool

    var body: some View {
        VStack(spacing: 0) {
            OfflineBanner()
            List {
                if let error = model.inboxError {
                    Section { Label(error, systemImage: "exclamationmark.triangle").foregroundStyle(.red).font(.subheadline) }
                }
                if !model.proposals.isEmpty {
                    Section("Add to Calendar") {
                        ForEach(model.proposals) { ProposalCard(proposal: $0).listRowInsets(.init(top: 6, leading: 12, bottom: 6, trailing: 12)) }
                    }
                }
                Section("Questions from Jerry") {
                    if model.questions.isEmpty && !model.inboxLoading {
                        Text("Nothing to answer.").foregroundStyle(.secondary)
                    }
                    ForEach(model.questions) { QuestionRow(question: $0) }
                }
            }
            .refreshable { await model.refreshInbox() }
        }
        .navigationTitle("Inbox")
        .toolbar { SettingsButton(showSettings: $showSettings) }
        .task { await model.refreshInbox() }
    }
}

private struct QuestionRow: View {
    @Environment(AppModel.self) private var model
    let question: InboxQuestion
    @State private var value = ""
    @State private var error: String?
    @State private var busy = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(question.prompt).font(.headline)
            HStack(spacing: 4) {
                if let merchant = question.recordMerchant {
                    Text(merchant).foregroundStyle(.secondary)
                }
                if let day = FactFormatting.day(question.recordOccurredDate) {
                    if question.recordMerchant != nil { Text("·").foregroundStyle(.secondary) }
                    DateLink(iso: question.recordOccurredDate, text: day)
                }
            }
            .font(.caption)
            TextField(question.suggestedValue.map { "Suggestion: \($0)" } ?? "Your answer", text: $value)
                .textFieldStyle(.roundedBorder)
                .submitLabel(.send)
                .onSubmit(submit)
            if let suggestion = question.suggestedValue, value.isEmpty {
                Button("Use \"\(suggestion)\"") { value = suggestion }.font(.footnote)
            }
            if let error { Text(error).font(.footnote).foregroundStyle(.red) }
            HStack {
                Button("Answer", action: submit)
                    .buttonStyle(.borderedProminent)
                    .disabled(value.trimmingCharacters(in: .whitespaces).isEmpty || busy)
                Button("Dismiss", role: .destructive) {
                    busy = true
                    Task { error = await model.dismiss(question); busy = false }
                }
                .buttonStyle(.bordered).disabled(busy)
                if busy { ProgressView() }
            }
            .controlSize(.small)
        }
        .padding(.vertical, 4)
    }

    private func submit() {
        let text = value.trimmingCharacters(in: .whitespaces)
        guard !text.isEmpty, !busy else { return }
        busy = true
        Task {
            error = await model.answer(question, value: text)
            busy = false
        }
    }
}
