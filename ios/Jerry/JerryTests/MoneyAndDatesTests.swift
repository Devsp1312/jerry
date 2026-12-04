import XCTest
@testable import Jerry

final class MoneyAndDatesTests: XCTestCase {
    func testUSDAndINRFormatting() {
        XCTAssertEqual(Money.format(1234.5, currency: "USD"), "$1,234.50")
        XCTAssertEqual(Money.format(123456, currency: "INR"), "₹1,23,456.00")
        XCTAssertEqual(Money.format(12345678.9, currency: "inr"), "₹1,23,45,678.90")
        XCTAssertEqual(Money.format(999, currency: "INR"), "₹999.00")
    }

    func testUnsupportedOrMissingCurrencyShowsUSD() {
        XCTAssertEqual(Money.format(20, currency: nil), "$20.00")
        XCTAssertEqual(Money.format(20, currency: "EUR"), "$20.00")
        XCTAssertEqual(FactFormatting.money(89, currency: "INR"), "₹89.00")
        XCTAssertNil(FactFormatting.money(nil, currency: "INR"))
    }

    func testOneLineSummaryUsesTheRightSymbol() throws {
        let json = #"{"id":1,"merchant":"Fake Shop","occurred_date":"2026-12-01","total":123456,"currency":"INR","items":[],"warranties":[]}"#
        let fact = try JSONCoding.decoder.decode(FactSummary.self, from: Data(json.utf8))
        XCTAssertTrue(FactFormatting.oneLine(fact).hasSuffix("₹1,23,456.00"))
    }

    func testCalshowURLCountsSecondsFromTheReferenceDate() throws {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        XCTAssertEqual(CalendarDay.calshowURL(for: "2001-01-02", calendar: calendar)?.absoluteString, "calshow:86400")
        XCTAssertEqual(CalendarDay.calshowURL(for: "2001-01-02T09:00:00Z", calendar: calendar)?.absoluteString, "calshow:86400")
        XCTAssertNil(CalendarDay.calshowURL(for: "someday", calendar: calendar))
        XCTAssertNil(CalendarDay.calshowURL(for: nil, calendar: calendar))
    }
}
