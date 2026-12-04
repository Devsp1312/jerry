import SwiftUI

/// A date that opens Apple Calendar on that day when tapped (`calshow:`). The existing
/// "Add to Calendar" flow is unchanged; this only jumps to the day for a look.
struct DateLink: View {
    let iso: String?
    let text: String
    var systemImage: String?

    var body: some View {
        if let url = CalendarDay.calshowURL(for: iso) {
            Link(destination: url) {
                if let systemImage {
                    Label(text, systemImage: systemImage)
                } else {
                    Text(text)
                }
            }
            .accessibilityHint("Opens Calendar on this day")
        } else if let systemImage {
            Label(text, systemImage: systemImage)
        } else {
            Text(text)
        }
    }
}

struct FactCard: View {
    let fact: FactSummary
    var title: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let title { Text(title).font(.caption.weight(.semibold)).foregroundStyle(.secondary).textCase(.uppercase) }
            HStack(alignment: .firstTextBaseline) {
                Text(fact.merchant ?? "Unknown merchant").font(.headline)
                Spacer()
                if let total = FactFormatting.money(fact.total, currency: fact.currency) { Text(total).font(.headline) }
            }
            if let date = FactFormatting.day(fact.occurredDate) {
                DateLink(iso: fact.occurredDate, text: date).font(.subheadline)
            } else {
                Text("Date unknown").font(.subheadline).foregroundStyle(.orange)
            }
            ForEach(Array(fact.items.enumerated()), id: \.offset) { _, item in
                Text("• " + itemLabel(item)).font(.subheadline)
            }
            ForEach(Array(fact.warranties.enumerated()), id: \.offset) { _, w in
                DateLink(iso: w.endDate, text: warrantyLabel(w), systemImage: "checkmark.shield").font(.footnote)
            }
            if let deadline = FactFormatting.day(fact.returnDeadline) {
                DateLink(iso: fact.returnDeadline, text: "Return by \(deadline)", systemImage: "arrow.uturn.left").font(.footnote)
            }
            if let eta = FactFormatting.day(fact.deliveryEta) {
                DateLink(iso: fact.deliveryEta, text: "Delivery \(eta)", systemImage: "shippingbox").font(.footnote)
            }
            HStack(spacing: 12) {
                if let order = fact.orderNumber { Text("Order \(order)") }
                if let last4 = fact.paymentLast4 { Text("Card •••• \(last4)") }
            }
            .font(.caption).foregroundStyle(.secondary)
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 14))
    }

    private func itemLabel(_ item: FactSummary.Item) -> String {
        let quantity = (item.quantity ?? 1) > 1 ? "\(item.quantity!.formatted()) × " : ""
        let detail = [item.brand, item.model].compactMap { $0 }.joined(separator: " ")
        return quantity + item.name + (detail.isEmpty ? "" : " (\(detail))")
    }

    private func warrantyLabel(_ w: FactSummary.Warranty) -> String {
        var text = "Warranty"
        if let months = w.durationMonths { text += " \(months) mo" }
        if let end = FactFormatting.day(w.endDate) { text += ", ends \(end)" }
        if w.verified == false { text += " (unverified)" }
        return text
    }
}

/// An "Add to Calendar" card. The event is written only when the button is tapped.
struct ProposalCard: View {
    @Environment(AppModel.self) private var model
    let proposal: CalendarProposal

    var body: some View {
        let state = model.cardStates[proposal.id]
        VStack(alignment: .leading, spacing: 8) {
            Label(proposal.title, systemImage: "calendar.badge.plus").font(.subheadline.weight(.semibold))
            if let day = FactFormatting.day(proposal.startAt) {
                DateLink(iso: proposal.startAt, text: day + " · all day", systemImage: "calendar").font(.footnote)
            }
            switch state {
            case .added:
                Label("Added to Calendar", systemImage: "checkmark.circle.fill").foregroundStyle(.green).font(.footnote)
            case .skipped:
                Label("Skipped", systemImage: "xmark.circle").foregroundStyle(.secondary).font(.footnote)
            case .working:
                ProgressView()
            case .failed(let message):
                Text(message).font(.footnote).foregroundStyle(.red)
                buttons
            case nil:
                buttons
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.accentColor.opacity(0.10), in: RoundedRectangle(cornerRadius: 14))
    }

    private var buttons: some View {
        HStack {
            Button("Add to Calendar") { Task { await model.addToCalendar(proposal) } }
                .buttonStyle(.borderedProminent)
            Button("Skip") { Task { await model.skip(proposal) } }
                .buttonStyle(.bordered)
        }
        .controlSize(.small)
    }
}
