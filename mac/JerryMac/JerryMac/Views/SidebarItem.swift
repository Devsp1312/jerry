import Foundation

enum SidebarItem: Hashable, CaseIterable, Identifiable {
    case all, saved, nothing, questions, errors, inbox, calendar, email

    var id: Self { self }

    var title: String {
        switch self {
        case .all: return "All activity"
        case .saved: return "Saved"
        case .nothing: return "Nothing to record"
        case .questions: return "Questions"
        case .errors: return "Errors"
        case .inbox: return "Inbox"
        case .calendar: return "Calendar"
        case .email: return "Email"
        }
    }

    var symbol: String {
        switch self {
        case .all: return "tray.full"
        case .saved: return "checkmark.circle"
        case .nothing: return "minus.circle"
        case .questions: return "questionmark.circle"
        case .errors: return "exclamationmark.triangle"
        case .inbox: return "bubble.left.and.text.bubble.right"
        case .calendar: return "calendar"
        case .email: return "envelope"
        }
    }

    var isActivity: Bool { self != .inbox && self != .calendar && self != .email }

    func includes(_ submission: Submission) -> Bool {
        switch self {
        case .all: return true
        case .saved: return submission.kind == .stored
        case .nothing: return submission.kind == .nothingToRecord || submission.kind == .skipped
        case .questions: return submission.kind == .question
        case .errors: return submission.kind == .error
        case .inbox, .calendar, .email: return false
        }
    }
}
