import SwiftUI

struct SubmissionDetail: View {
    let submission: Submission

    var body: some View {
        Form {
            Section {
                HStack(spacing: 12) {
                    Image(systemName: submission.statusSymbol)
                        .font(.largeTitle)
                        .foregroundStyle(submission.statusColor)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(submission.statusLabel).font(.title2.bold())
                        Text("\(submission.sourceLabel) · \(Fmt.moment(submission.submittedAt))")
                            .foregroundStyle(.secondary)
                    }
                }
                if let explanation = submission.errorExplanation {
                    Text(explanation)
                }
                if let note = submission.note, !note.isEmpty {
                    LabeledContent("Jerry said") { Text(note).multilineTextAlignment(.trailing) }
                }
                if let preview = submission.preview, !preview.isEmpty {
                    LabeledContent("What you sent") { Text(preview).multilineTextAlignment(.trailing) }
                }
            }

            if let bundle = submission.record {
                RecordSections(bundle: bundle)
            } else if submission.kind == .stored {
                Section { Text("The saved record was deleted.").foregroundStyle(.secondary) }
            }

            Section("Details") {
                LabeledContent("Submission", value: "#\(submission.id)")
                if let recordId = submission.recordId { LabeledContent("Record", value: "#\(recordId)") }
                if let chars = submission.inputChars { LabeledContent("Length sent", value: "\(chars) characters") }
                Text("Jerry keeps only the facts it extracted. The text or receipt you send is never stored on the Mac, so it cannot be shown again here.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
        }
        .formStyle(.grouped)
        .navigationTitle(submission.title)
    }
}

struct RecordSections: View {
    let bundle: RecordBundle

    var body: some View {
        let r = bundle.record
        Section("What Jerry stored") {
            row("Merchant", r.merchant)
            row("Category", r.category?.humanized)
            DateRow(label: "Date", iso: r.occurredDate)
            if let total = r.total { LabeledContent("Total", value: Fmt.money(total, currency: r.currency)) }
            if let subtotal = r.subtotal { LabeledContent("Subtotal", value: Fmt.money(subtotal, currency: r.currency)) }
            if let tax = r.tax { LabeledContent("Tax", value: Fmt.money(tax, currency: r.currency)) }
            row("Order number", r.orderNumber)
            if let last4 = r.paymentLast4 {
                LabeledContent("Card", value: [r.paymentNetwork?.humanized, "•••• \(last4)"].compactMap { $0 }.joined(separator: " "))
            }
            DateRow(label: "Return by", iso: r.returnDeadline)
            row("Delivery", r.deliveryStatus?.humanized)
            DateRow(label: "Expected", iso: r.deliveryEta)
            row("Tracking", r.trackingNumber)
            if let confidence = r.confidence {
                LabeledContent("Confidence", value: confidence.formatted(.percent.precision(.fractionLength(0))))
            }
        }
        if !bundle.items.isEmpty {
            Section("Items") {
                ForEach(bundle.items, id: \.id) { item in
                    LabeledContent {
                        if let price = item.unitPrice {
                            Text(Fmt.money(price, currency: r.currency))
                        }
                    } label: {
                        VStack(alignment: .leading) {
                            Text(item.name)
                            let detail = [item.brand, item.model].compactMap { $0 }.joined(separator: " · ")
                            if !detail.isEmpty || (item.quantity ?? 1) != 1 {
                                Text([detail, (item.quantity ?? 1) != 1 ? "×\(item.quantity!.formatted())" : ""]
                                    .filter { !$0.isEmpty }.joined(separator: "  "))
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                }
            }
        }
        if !bundle.warranties.isEmpty {
            Section("Warranties") {
                ForEach(bundle.warranties, id: \.id) { warranty in
                    if let end = warranty.endDate, Fmt.day(end) != nil {
                        DateRow(label: warranty.itemName ?? "Warranty", iso: end,
                                suffix: warranty.durationMonths.map { "\($0) months" })
                    } else {
                        LabeledContent(warranty.itemName ?? "Warranty") {
                            Text(warranty.durationMonths.map { "\($0) months" } ?? "")
                        }
                    }
                }
            }
        }
        if !bundle.events.isEmpty {
            Section("Calendar") {
                ForEach(bundle.events) { event in
                    DateRow(label: event.title, iso: event.startAt, suffix: event.syncState.humanized)
                }
            }
        }
        if !bundle.inboxQuestions.isEmpty {
            Section("Questions for you") {
                ForEach(bundle.inboxQuestions) { question in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(question.prompt)
                        Text(question.answer.map { "Answered: \($0)" } ?? question.status.humanized)
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
        }
    }

    @ViewBuilder
    private func row(_ label: String, _ value: String?) -> some View {
        if let value, !value.isEmpty { LabeledContent(label, value: value) }
    }
}
