import Foundation
import SwiftUI

extension Submission {
    enum Kind: String, CaseIterable {
        case stored, nothingToRecord = "nothing_to_record", question
        case skipped = "skipped_excluded", error
    }

    var kind: Kind { Kind(rawValue: status) ?? .error }

    var statusLabel: String {
        switch kind {
        case .stored: return "Saved"
        case .nothingToRecord: return "Nothing to record"
        case .question: return "Question"
        case .skipped: return "Skipped"
        case .error: return "Error"
        }
    }

    var statusSymbol: String {
        switch kind {
        case .stored: return "checkmark.circle.fill"
        case .nothingToRecord: return "minus.circle"
        case .question: return "questionmark.circle.fill"
        case .skipped: return "hand.raised.fill"
        case .error: return "exclamationmark.triangle.fill"
        }
    }

    var statusColor: Color {
        switch kind {
        case .stored: return .green
        case .nothingToRecord: return .secondary
        case .question: return .blue
        case .skipped: return .orange
        case .error: return .red
        }
    }

    var sourceLabel: String {
        switch sourceType {
        case "email": return "Email"
        case "upload": return "Receipt scan"
        default: return "Text"
        }
    }

    var errorExplanation: String? {
        guard kind == .error else { return nil }
        switch errorKind {
        case "model_unavailable": return "The local model on the Mac was not available."
        case "model_error": return "The local model returned an error."
        case "extraction_failed": return "Jerry could not turn this into a record."
        default: return "Something went wrong on the Mac."
        }
    }

    var title: String {
        switch kind {
        case .stored:
            return record?.record.merchant ?? "Saved purchase"
        case .nothingToRecord, .question:
            if let preview, !preview.isEmpty { return "\u{201C}\(preview)\u{201D}" }
            return statusLabel
        case .skipped: return "Skipped: sensitive content"
        case .error: return errorExplanation ?? "Error"
        }
    }

    var subtitle: String {
        switch kind {
        case .stored:
            guard let bundle = record else { return "Record removed" }
            var parts: [String] = []
            if let first = bundle.items.first {
                parts.append(bundle.items.count > 1 ? "\(first.name) +\(bundle.items.count - 1)" : first.name)
            }
            if let total = bundle.record.total {
                parts.append(Fmt.money(total, currency: bundle.record.currency))
            }
            return parts.joined(separator: " · ")
        case .nothingToRecord, .question, .skipped: return note ?? ""
        case .error: return sourceLabel
        }
    }

    var date: Date? { Fmt.parse(submittedAt) }

    var searchText: String {
        var parts = [statusLabel, sourceLabel, preview ?? "", note ?? "", errorExplanation ?? "", status]
        if let bundle = record {
            let r = bundle.record
            parts += [r.merchant, r.category, r.occurredDate, r.orderNumber, r.paymentLast4, r.paymentNetwork,
                      r.trackingNumber, r.deliveryStatus, r.total.map { String($0) }].compactMap { $0 }
            for item in bundle.items { parts += [item.name, item.brand ?? "", item.model ?? ""] }
            for event in bundle.events { parts.append(event.title) }
            for question in bundle.inboxQuestions { parts.append(question.prompt) }
        }
        return parts.joined(separator: " ").lowercased()
    }
}

enum Fmt {
    static func parse(_ iso: String?) -> Date? {
        guard var text = iso, !text.isEmpty else { return nil }
        if let dot = text.firstIndex(of: "."),
           let end = text[dot...].firstIndex(where: { !$0.isNumber && $0 != "." }) {
            text.removeSubrange(dot..<end)
        }
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        if let date = formatter.date(from: text) { return date }
        formatter.formatOptions = [.withFullDate]
        return formatter.date(from: text)
    }

    static func day(_ iso: String?) -> String? {
        guard let iso, !iso.isEmpty else { return nil }
        let parsed = DateFormatter()
        parsed.dateFormat = "yyyy-MM-dd"
        parsed.locale = Locale(identifier: "en_US_POSIX")
        guard let date = parsed.date(from: String(iso.prefix(10))) else { return iso }
        return date.formatted(.dateTime.month(.abbreviated).day().year())
    }

    static func moment(_ iso: String?) -> String {
        guard let date = parse(iso) else { return iso ?? "" }
        return date.formatted(.dateTime.month(.abbreviated).day().hour().minute())
    }

    static func money(_ value: Double, currency: String?) -> String {
        value.formatted(.currency(code: (currency?.isEmpty == false) ? currency! : "USD"))
    }
}

extension String {
    var humanized: String {
        replacingOccurrences(of: "_", with: " ").capitalized
    }
}
