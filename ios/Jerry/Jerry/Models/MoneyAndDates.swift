import Foundation

/// Jerry stores money as USD or INR only. Anything else is shown as USD, matching the
/// backend rule (see jerry/currency.py): USD is formatted like $1,234.50 and INR like
/// ₹1,23,456.00 with Indian digit grouping.
enum Money {
    static func format(_ amount: Double, currency: String?) -> String {
        let formatter = NumberFormatter()
        formatter.numberStyle = .currency
        formatter.minimumFractionDigits = 2
        formatter.maximumFractionDigits = 2
        switch currency?.uppercased() {
        case "INR":
            formatter.locale = Locale(identifier: "en_IN")
            formatter.currencyCode = "INR"
            formatter.currencySymbol = "₹"
        default:
            formatter.locale = Locale(identifier: "en_US")
            formatter.currencyCode = "USD"
            formatter.currencySymbol = "$"
        }
        return formatter.string(from: NSNumber(value: amount)) ?? String(format: "%.2f", amount)
    }
}

/// Turns the API's YYYY-MM-DD (or full ISO timestamps) into the day the user means, in their own time zone.
enum CalendarDay {
    static func date(from iso: String?, calendar: Calendar = .current) -> Date? {
        guard let iso, iso.count >= 10 else { return nil }
        let parts = iso.prefix(10).split(separator: "-").compactMap { Int($0) }
        guard parts.count == 3 else { return nil }
        var components = DateComponents()
        components.year = parts[0]
        components.month = parts[1]
        components.day = parts[2]
        components.hour = 0
        return calendar.date(from: components)
    }

    /// `calshow:` opens Calendar on that day (seconds since 2001-01-01).
    static func calshowURL(for iso: String?, calendar: Calendar = .current) -> URL? {
        guard let date = date(from: iso, calendar: calendar) else { return nil }
        return URL(string: "calshow:\(Int(date.timeIntervalSinceReferenceDate))")
    }
}
