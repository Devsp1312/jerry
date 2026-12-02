import XCTest
@testable import Jerry

final class FactCacheTests: XCTestCase {
    private let now = ISO8601DateFormatter().date(from: "2026-12-01T12:00:00Z")!
    private var calendar: Calendar {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = TimeZone(identifier: "UTC")!
        return c
    }

    private func makeCache() throws -> FactCache { try FactCache() }

    func testReplaceAndSearchByMerchantItemAndPrefix() throws {
        let cache = try makeCache()
        try cache.replaceAll(with: [
            Fixtures.bundle(id: 1, merchant: "Best Buy", item: "Sony headphones", warranty: true),
            Fixtures.bundle(id: 2, merchant: "Jiffy Lube", date: "2026-11-25", category: "auto", item: "Oil change"),
        ], now: now, calendar: calendar)

        XCTAssertEqual(try cache.count(), 2)
        XCTAssertEqual(try cache.search("headph").map(\.id), [1])
        XCTAssertEqual(try cache.search("jiffy oil").map(\.id), [2])
        XCTAssertTrue(try cache.search("nonexistent").isEmpty)
        let hit = try XCTUnwrap(try cache.search("sony").first)
        XCTAssertEqual(hit.warranties.first?.durationMonths, 12)
        XCTAssertEqual(hit.items.first?.name, "Sony headphones")
    }

    func testBlankQueryListsNewestFirstAndCategoryFilters() throws {
        let cache = try makeCache()
        try cache.replaceAll(with: [
            Fixtures.bundle(id: 1, date: "2026-10-01", category: "electronics"),
            Fixtures.bundle(id: 2, date: "2026-11-15", category: "auto"),
            Fixtures.bundle(id: 3, date: "2026-11-01", category: "electronics"),
        ], now: now, calendar: calendar)
        XCTAssertEqual(try cache.search("").map(\.id), [2, 3, 1])
        XCTAssertEqual(try cache.search("", category: "electronics").map(\.id), [3, 1])
        XCTAssertEqual(try cache.categories(), ["auto", "electronics"])
    }

    func testRecordsOlderThanWindowAreDropped() throws {
        let cache = try makeCache()
        try cache.replaceAll(with: [
            Fixtures.bundle(id: 1, date: "2026-11-30"),
            Fixtures.bundle(id: 2, date: "2026-06-05"),
            Fixtures.bundle(id: 3, date: "2026-05-01"),
        ], now: now, calendar: calendar)
        XCTAssertEqual(Set(try cache.search("").map(\.id)), [1, 2])
        XCTAssertEqual(FactCache.cutoffString(now: now, calendar: calendar), "2026-06-04")
    }

    func testReplaceIsFullReplaceAndRecordsLastSync() throws {
        let cache = try makeCache()
        XCTAssertNil(cache.lastSync)
        try cache.replaceAll(with: [Fixtures.bundle(id: 1, merchant: "Old Shop")], now: now, calendar: calendar)
        try cache.replaceAll(with: [Fixtures.bundle(id: 2, merchant: "New Shop")], now: now, calendar: calendar)
        XCTAssertEqual(try cache.search("old").count, 0)
        XCTAssertEqual(try cache.search("new").map(\.id), [2])
        XCTAssertEqual(try XCTUnwrap(cache.lastSync).timeIntervalSince1970, now.timeIntervalSince1970, accuracy: 1)
    }

    func testPunctuationInQueryDoesNotBreakSearch() throws {
        let cache = try makeCache()
        try cache.replaceAll(with: [Fixtures.bundle(id: 1, merchant: "Trader Joe's")], now: now, calendar: calendar)
        XCTAssertNoThrow(try cache.search("\"joe's\" OR (*"))
        XCTAssertEqual(try cache.search("joe's").map(\.id), [1])
    }

    func testBundleRoundTripAndClear() throws {
        let cache = try makeCache()
        let bundle = Fixtures.bundle(id: 5, warranty: true)
        try cache.replaceAll(with: [bundle], now: now, calendar: calendar)
        XCTAssertEqual(try cache.bundle(id: 5), bundle)
        try cache.clear()
        XCTAssertEqual(try cache.count(), 0)
        XCTAssertNil(cache.lastSync)
    }

    func testPersistsToDiskAcrossOpens() throws {
        let path = NSTemporaryDirectory() + "jerry-cache-\(UUID().uuidString).sqlite"
        defer { ["", "-wal", "-shm"].forEach { try? FileManager.default.removeItem(atPath: path + $0) } }
        do {
            let cache = try FactCache(path: path)
            try cache.replaceAll(with: [Fixtures.bundle(id: 1)], now: now, calendar: calendar)
        }
        XCTAssertEqual(try FactCache(path: path).count(), 1)
    }
}
