import XCTest
@testable import Jerry

final class ConfigTests: XCTestCase {
    func testParsesTokenFromEnvFile() {
        let file = """
        # comment
        JERRY_HOST=127.0.0.1
        JERRY_API_TOKEN="abc123"
        JERRY_PORT=8787
        """
        XCTAssertEqual(MacConfig.parseToken(fromEnvFile: file), "abc123")
        XCTAssertEqual(MacConfig.parseToken(fromEnvFile: "export JERRY_API_TOKEN=plain"), "plain")
        XCTAssertNil(MacConfig.parseToken(fromEnvFile: "# JERRY_API_TOKEN=commented\nJERRY_API_TOKEN="))
        XCTAssertNil(MacConfig.parseToken(fromEnvFile: "OTHER=1"))
    }

    func testFallsBackToKeychainWhenNoEnvFile() {
        let store = InMemoryTokenStore(token: "from-keychain")
        let missing = URL(fileURLWithPath: "/nonexistent/jerry.env")
        let found = MacConfig.loadToken(envFile: missing, keychain: store)
        XCTAssertEqual(found?.token, "from-keychain")
        XCTAssertEqual(found?.source, .keychain)
        XCTAssertNil(MacConfig.loadToken(envFile: missing, keychain: InMemoryTokenStore()))
    }
}

final class FormattingTests: XCTestCase {
    func testParsesServiceTimestamps() {
        XCTAssertNotNil(Fmt.parse("2026-12-02T02:52:00.123456+00:00"))
        XCTAssertNotNil(Fmt.parse("2026-12-02T02:52:00+00:00"))
        XCTAssertNil(Fmt.parse(nil))
    }

    func testSubmissionLabelsAndSearch() throws {
        let json = """
        {"id":3,"submitted_at":"2026-12-02T02:52:00+00:00","source_type":"text","status":"question",
         "record_id":null,"note":"That looks like a question","preview":"when does my warranty end?",
         "input_chars":27,"error_kind":null,"record":null}
        """
        let item = try JSONCoding.decoder.decode(Submission.self, from: Data(json.utf8))
        XCTAssertEqual(item.statusLabel, "Question")
        XCTAssertTrue(item.searchText.contains("warranty"))
        XCTAssertTrue(SidebarItem.questions.includes(item))
        XCTAssertFalse(SidebarItem.saved.includes(item))
    }
}

private struct StubTransport: HTTPTransport {
    let handler: @Sendable (URLRequest) -> (Int, String)
    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let (status, body) = handler(request)
        let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!
        return (Data(body.utf8), response)
    }
}

@MainActor
final class ActivityStoreTests: XCTestCase {
    private let bundle = """
    {"record":{"id":7,"merchant":"Fake Shop","submitted_at":"2026-12-01T10:00:00+00:00","total":12.0,"currency":"USD"},
     "items":[{"id":1,"name":"Widget"}],"warranties":[],"events":[],"inbox_questions":[]}
    """

    func testFallsBackToSyncWhenServiceHasNoActivityEndpoint() async {
        let bundle = bundle
        let transport = StubTransport { request in
            switch request.url!.path {
            case "/v1/activity": return (404, #"{"detail":"Not Found"}"#)
            case "/v1/sync": return (200, #"{"since":"x","total":1,"offset":0,"records":[\#(bundle)]}"#)
            case "/v1/inbox": return (200, #"{"questions":[]}"#)
            case "/v1/events": return (200, #"{"events":[]}"#)
            default: return (500, "{}")
            }
        }
        let client = APIClient(baseURL: URL(string: "http://127.0.0.1:8787")!, token: "t", transport: transport)
        let store = ActivityStore(makeClient: { (client, nil) })
        await store.refresh()
        XCTAssertEqual(store.connection, .connected)
        XCTAssertTrue(store.legacyService)
        XCTAssertEqual(store.submissions.first?.record?.record.merchant, "Fake Shop")
        XCTAssertEqual(store.submissions.first?.title, "Fake Shop")
    }

    func testRejectedTokenIsReported() async {
        let transport = StubTransport { _ in (401, #"{"detail":"nope"}"#) }
        let client = APIClient(baseURL: URL(string: "http://127.0.0.1:8787")!, token: "bad", transport: transport)
        let store = ActivityStore(makeClient: { (client, nil) })
        await store.refresh()
        XCTAssertEqual(store.connection, .unauthorized)
    }

    func testNewSubmissionsAreUnseenUntilSelected() async {
        nonisolated(unsafe) var items = #"[{"id":1,"submitted_at":"2026-12-01T10:00:00+00:00","source_type":"text","status":"nothing_to_record"}]"#
        let transport = StubTransport { request in
            switch request.url!.path {
            case "/v1/activity": return (200, #"{"total":1,"latest_id":1,"offset":0,"items":\#(items)}"#)
            case "/v1/inbox": return (200, #"{"questions":[]}"#)
            default: return (200, #"{"events":[]}"#)
            }
        }
        let client = APIClient(baseURL: URL(string: "http://127.0.0.1:8787")!, token: "t", transport: transport)
        let store = ActivityStore(makeClient: { (client, nil) })
        await store.refresh()
        XCTAssertEqual(store.unseenCount, 0)
        items = #"[{"id":2,"submitted_at":"2026-12-01T11:00:00+00:00","source_type":"text","status":"error","error_kind":"model_unavailable"},{"id":1,"submitted_at":"2026-12-01T10:00:00+00:00","source_type":"text","status":"nothing_to_record"}]"#
        await store.refresh()
        XCTAssertEqual(store.unseenCount, 1)
        store.markSeen(2)
        XCTAssertEqual(store.unseenCount, 0)
    }
}

final class MoneyAndCalendarTests: XCTestCase {
    func testUSDAndINRFormatting() {
        XCTAssertEqual(Money.format(1234.5, currency: "USD"), "$1,234.50")
        XCTAssertEqual(Money.format(123456, currency: "INR"), "₹1,23,456.00")
        XCTAssertEqual(Money.format(12345678.9, currency: "inr"), "₹1,23,45,678.90")
        XCTAssertEqual(Money.format(999, currency: "INR"), "₹999.00")
        XCTAssertEqual(Money.format(-1500, currency: "INR"), "-₹1,500.00")
    }

    func testUnsupportedOrMissingCurrencyShowsUSD() {
        XCTAssertEqual(Money.format(20, currency: nil), "$20.00")
        XCTAssertEqual(Money.format(20, currency: "EUR"), "$20.00")
        XCTAssertEqual(Fmt.money(89, currency: "INR"), "₹89.00")
    }

    func testDayParsingUsesTheLocalCalendar() throws {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "America/New_York")!
        let date = try XCTUnwrap(CalendarDay.date(from: "2026-12-24", calendar: calendar))
        let parts = calendar.dateComponents([.year, .month, .day, .hour], from: date)
        XCTAssertEqual([parts.year, parts.month, parts.day, parts.hour], [2026, 12, 24, 0])
        XCTAssertEqual(CalendarDay.date(from: "2026-12-24T09:00:00-05:00", calendar: calendar), date)
        XCTAssertNil(CalendarDay.date(from: "soon", calendar: calendar))
        XCTAssertNil(CalendarDay.date(from: nil, calendar: calendar))
    }

    func testCalshowURLCountsSecondsFromTheReferenceDate() throws {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        let url = try XCTUnwrap(CalendarDay.calshowURL(for: "2001-01-02", calendar: calendar))
        XCTAssertEqual(url.absoluteString, "calshow:86400")
    }

    func testAppleScriptTargetsThatDay() throws {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        let date = try XCTUnwrap(CalendarDay.date(from: "2027-03-09", calendar: calendar))
        let script = CalendarOpener.script(for: date, calendar: calendar)
        XCTAssertTrue(script.contains("set year of d to 2027"))
        XCTAssertTrue(script.contains("set month of d to 3"))
        XCTAssertTrue(script.contains("set day of d to 9"))
        XCTAssertTrue(script.contains("view calendar at d"))
    }
}

final class EmailStatusTests: XCTestCase {
    private func decode(_ json: String) throws -> EmailStatus {
        try JSONCoding.decoder.decode(EmailStatus.self, from: Data(json.utf8))
    }

    func testDecodesWorkerStatus() throws {
        let status = try decode("""
        {"state":"ok","configured":true,"mailbox":"jerry@example.com","host":"imap.example.com","folder":"INBOX",
         "poll_interval_s":300,"last_ok_at":"2026-12-03T22:00:00+00:00","last_error":null,
         "totals":{"seen":5,"ingested":3,"duplicates":2},"stale":false}
        """)
        XCTAssertEqual(status.mailbox, "jerry@example.com")
        XCTAssertEqual(status.totals?.ingested, 3)
        XCTAssertEqual(status.headline, "Checking the mailbox")
    }

    func testUnconfiguredAndErrorWording() throws {
        let idle = try decode(#"{"state":"not_configured","configured":false}"#)
        XCTAssertEqual(idle.headline, "Waiting for mailbox details")
        XCTAssertTrue(idle.explanation.contains("setup-email.sh"))
        let bad = try decode(#"{"state":"error","configured":true,"last_error":"login_failed"}"#)
        XCTAssertTrue(bad.explanation.contains("app password"))
        let off = try decode(#"{"state":"not_running","configured":false}"#)
        XCTAssertEqual(off.headline, "Email is not set up")
    }

    @MainActor
    func testStoreKeepsWorkingWhenServiceHasNoEmailEndpoint() async {
        let transport = StubTransport2 { request in
            switch request.url!.path {
            case "/v1/activity": return (200, #"{"total":0,"latest_id":0,"offset":0,"items":[]}"#)
            case "/v1/inbox": return (200, #"{"questions":[]}"#)
            case "/v1/email/status": return (200, #"{"state":"not_configured","configured":false}"#)
            default: return (200, #"{"events":[]}"#)
            }
        }
        let client = APIClient(baseURL: URL(string: "http://127.0.0.1:8787")!, token: "t", transport: transport)
        let store = ActivityStore(makeClient: { (client, nil) })
        await store.refresh()
        XCTAssertEqual(store.connection, .connected)
        XCTAssertEqual(store.emailStatus?.state, "not_configured")
    }
}

private struct StubTransport2: HTTPTransport {
    let handler: @Sendable (URLRequest) -> (Int, String)
    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let (status, body) = handler(request)
        return (Data(body.utf8), HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!)
    }
}
