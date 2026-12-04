import AppKit
import SwiftUI

/// Opens Calendar on a given day. macOS has no reliable `calshow:` handler, so this asks Calendar
/// itself through AppleScript (the first use shows the system "control Calendar" permission prompt)
/// and falls back to just launching Calendar.
enum CalendarOpener {
    static func script(for date: Date, calendar: Calendar = .current) -> String {
        let c = calendar.dateComponents([.year, .month, .day], from: date)
        return """
        set d to current date
        set day of d to 1
        set year of d to \(c.year ?? 2001)
        set month of d to \(c.month ?? 1)
        set day of d to \(c.day ?? 1)
        set time of d to 0
        tell application "Calendar"
            activate
            switch view to day view
            view calendar at d
        end tell
        """
    }

    static func open(day iso: String?) {
        guard let date = CalendarDay.date(from: iso) else { return openCalendarApp() }
        let source = script(for: date)
        DispatchQueue.global(qos: .userInitiated).async {
            var error: NSDictionary?
            NSAppleScript(source: source)?.executeAndReturnError(&error)
            if error != nil { DispatchQueue.main.async { openCalendarApp() } }
        }
    }

    private static func openCalendarApp() {
        guard let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.apple.iCal") else { return }
        NSWorkspace.shared.openApplication(at: url, configuration: NSWorkspace.OpenConfiguration())
    }
}

/// A label plus a date that opens Calendar on that day when clicked.
struct DateRow: View {
    let label: String
    let iso: String?
    var suffix: String? = nil

    var body: some View {
        if let text = Fmt.day(iso), !text.isEmpty {
            LabeledContent(label) {
                Button {
                    CalendarOpener.open(day: iso)
                } label: {
                    Label([text, suffix].compactMap { $0 }.joined(separator: " · "), systemImage: "calendar")
                        .labelStyle(.titleAndIcon)
                }
                .buttonStyle(.link)
                .help("Open Calendar on this day")
            }
        }
    }
}
