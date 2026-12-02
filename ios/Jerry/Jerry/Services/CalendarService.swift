import EventKit
import Foundation

protocol CalendarWriting: Sendable {
    /// Creates the event and returns its EventKit identifier. Only ever called after the user taps.
    func addEvent(title: String, day: Date, notes: String?) async throws -> String
}

enum CalendarError: Error, LocalizedError {
    case accessDenied
    case noCalendar
    case badDate(String)

    var errorDescription: String? {
        switch self {
        case .accessDenied: return "Calendar access is off. Allow it for Jerry in Settings > Privacy > Calendars."
        case .noCalendar: return "No default calendar to add the event to."
        case .badDate(let value): return "Could not read the date \(value)."
        }
    }
}

/// Writes all-day events to the default calendar using write-only access, so Jerry can add
/// events but never read the calendar.
struct EventKitCalendarService: CalendarWriting {
    func addEvent(title: String, day: Date, notes: String?) async throws -> String {
        let store = EKEventStore()
        let granted = try await store.requestWriteOnlyAccessToEvents()
        guard granted else { throw CalendarError.accessDenied }
        guard let calendar = store.defaultCalendarForNewEvents else { throw CalendarError.noCalendar }

        let event = EKEvent(eventStore: store)
        event.calendar = calendar
        event.title = title
        event.notes = notes
        event.isAllDay = true
        event.startDate = day
        event.endDate = day
        try store.save(event, span: .thisEvent, commit: true)
        return event.eventIdentifier ?? UUID().uuidString
    }

    static func parseDay(_ value: String) throws -> Date {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = .current
        formatter.dateFormat = "yyyy-MM-dd"
        guard let date = formatter.date(from: String(value.prefix(10))) else { throw CalendarError.badDate(value) }
        return date
    }
}
