import XCTest
@testable import Jerry

final class APIClientTests: XCTestCase {
    private let base = URL(string: "https://jerry.example.ts.net")!

    private func client(token: String? = "secret-token", _ handler: @escaping StubTransport.Handler) -> (APIClient, StubTransport) {
        let transport = StubTransport(handler)
        return (APIClient(baseURL: base, token: token, transport: transport), transport)
    }

    func testSubmitSendsBearerTokenAndSnakeCaseBody() async throws {
        let (api, transport) = client { _ in
            StubTransport.json(["status": "stored", "record_id": 7, "warnings": [], "record": Fixtures.record(id: 7)])
        }
        let date = Date(timeIntervalSince1970: 1_800_000_000)
        let response = try await api.submit(text: "Bought a widget", submittedAt: date, timeZone: TimeZone(identifier: "America/New_York")!)

        let request = try XCTUnwrap(transport.requests.first)
        XCTAssertEqual(request.url?.absoluteString, "https://jerry.example.ts.net/v1/submit")
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer secret-token")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: try XCTUnwrap(request.httpBody)) as? [String: String])
        XCTAssertEqual(body["text"], "Bought a widget")
        XCTAssertEqual(body["source_type"], "text")
        XCTAssertTrue(try XCTUnwrap(body["submitted_at"]).hasSuffix("-05:00") || body["submitted_at"]!.hasSuffix("-04:00"))
        XCTAssertEqual(response.record?.record.merchant, "Acme Store")
        XCTAssertEqual(response.recordId, 7)
    }

    func testSkippedExcludedSubmitIsRecognised() async throws {
        let (api, _) = client { _ in
            StubTransport.json(["status": "skipped_excluded", "note": "Excluded category", "record_id": NSNull(), "warnings": []])
        }
        let response = try await api.submit(text: "prescription")
        XCTAssertTrue(response.isSkippedExcluded)
        XCTAssertNil(response.record)
    }

    func testMissingTokenFailsBeforeAnyRequest() async {
        let (api, transport) = client(token: nil) { _ in StubTransport.json([:]) }
        do {
            _ = try await api.inbox()
            XCTFail("expected notConfigured")
        } catch {
            XCTAssertEqual(error as? APIError, .notConfigured)
        }
        XCTAssertTrue(transport.requests.isEmpty)
    }

    func testHealthDoesNotSendToken() async throws {
        let (api, transport) = client { _ in StubTransport.json(["status": "ok", "service": "jerry", "version": "0.1.0"]) }
        let health = try await api.health()
        XCTAssertEqual(health.status, "ok")
        XCTAssertNil(transport.requests.first?.value(forHTTPHeaderField: "Authorization"))
    }

    func testUnauthorizedAndServerErrorsAreMapped() async {
        let (unauthorized, _) = client { _ in StubTransport.json(["detail": "bad token"], status: 401) }
        do { _ = try await unauthorized.inbox(); XCTFail() } catch { XCTAssertEqual(error as? APIError, .unauthorized) }

        let (failing, _) = client { _ in StubTransport.json(["detail": "model offline"], status: 503) }
        do {
            _ = try await failing.ask("anything")
            XCTFail()
        } catch {
            let apiError = try? XCTUnwrap(error as? APIError)
            XCTAssertEqual(apiError, .server(status: 503, detail: "model offline"))
            XCTAssertEqual(apiError?.isConnectivity, true)
        }
    }

    func testTransportFailureBecomesConnectivityError() async {
        let (api, _) = client { _ in throw URLError(.notConnectedToInternet) }
        do { _ = try await api.inbox(); XCTFail() } catch {
            guard case .network = (error as? APIError) else { return XCTFail("\(error)") }
            XCTAssertTrue((error as! APIError).isConnectivity)
        }
    }

    func testMalformedReplyIsADecodingError() async {
        let (api, _) = client { _ in StubTransport.json(["unexpected": true]) }
        do { _ = try await api.inbox(); XCTFail() } catch {
            guard case .decoding = (error as? APIError) else { return XCTFail("\(error)") }
        }
    }

    func testInboxQueryAndDecoding() async throws {
        let (api, transport) = client { _ in
            StubTransport.json(["questions": [[
                "id": 3, "record_id": 7, "item_id": NSNull(), "field_path": "occurred_date",
                "prompt": "What date was this?", "suggested_value": "2026-11-19", "answer": NSNull(),
                "status": "open", "created_at": "2026-11-20T10:00:00", "record_merchant": "Acme Store",
                "record_occurred_date": NSNull(),
            ]]])
        }
        let questions = try await api.inbox()
        XCTAssertEqual(transport.requests.first?.url?.query, "status=open")
        XCTAssertEqual(questions.first?.prompt, "What date was this?")
        XCTAssertEqual(questions.first?.suggestedValue, "2026-11-19")
    }

    func testAnswerPostsValue() async throws {
        let (api, transport) = client { _ in StubTransport.json(Fixtures.record(id: 7)) }
        _ = try await api.answer(questionId: 3, value: "2026-11-19")
        let request = try XCTUnwrap(transport.requests.first)
        XCTAssertEqual(request.url?.path, "/v1/inbox/3/answer")
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: try XCTUnwrap(request.httpBody)) as? [String: String])
        XCTAssertEqual(body, ["value": "2026-11-19"])
    }

    func testEventSyncReportsCalendarId() async throws {
        let (api, transport) = client { _ in StubTransport.json(["status": "ok"]) }
        try await api.markEventSynced(id: 9, calendarEventId: "EK-123")
        try await api.markEventDeclined(id: 10)
        XCTAssertEqual(transport.requests[0].url?.path, "/v1/events/9/synced")
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: try XCTUnwrap(transport.requests[0].httpBody)) as? [String: String])
        XCTAssertEqual(body, ["calendar_event_id": "EK-123"])
        XCTAssertEqual(transport.requests[1].url?.path, "/v1/events/10/declined")
    }

    func testSyncWindowPagesUntilTotal() async throws {
        let (api, transport) = client { request in
            let items = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)!.queryItems ?? []
            let offset = Int(items.first { $0.name == "offset" }?.value ?? "0")!
            let ids = offset == 0 ? [1, 2] : [3]
            return StubTransport.json(["since": "2026-06-01", "total": 3, "offset": offset,
                                       "records": ids.map { Fixtures.record(id: $0) }])
        }
        let all = try await api.syncWindow(days: 180, pageSize: 2)
        XCTAssertEqual(all.map(\.record.id), [1, 2, 3])
        XCTAssertEqual(transport.requests.count, 2)
    }

    func testBaseURLWithPathPrefixAndTrailingSlash() throws {
        let api = APIClient(baseURL: URL(string: "https://host.example/jerry/")!, token: "t", transport: StubTransport { _ in (200, Data()) })
        XCTAssertEqual(try api.makeURL("/v1/search", query: [("q", "a b")]).absoluteString,
                       "https://host.example/jerry/v1/search?q=a%20b")
    }
}

final class ServerSettingsTests: XCTestCase {
    func testHTTPSRequiredExceptLoopback() throws {
        XCTAssertNoThrow(try ServerSettings.validate("https://mac.tail1234.ts.net"))
        XCTAssertNoThrow(try ServerSettings.validate("http://localhost:8787"))
        XCTAssertNoThrow(try ServerSettings.validate("http://127.0.0.1:8787"))
        XCTAssertThrowsError(try ServerSettings.validate("http://mac.tail1234.ts.net")) {
            XCTAssertEqual($0 as? ServerSettings.ValidationError, .notHTTPS)
        }
        XCTAssertThrowsError(try ServerSettings.validate("   ")) {
            XCTAssertEqual($0 as? ServerSettings.ValidationError, .empty)
        }
        XCTAssertThrowsError(try ServerSettings.validate("https://user:pw@host.example"))
        XCTAssertThrowsError(try ServerSettings.validate("not a url"))
    }

    func testDefaultsToTailscaleAddressUntilChanged() {
        let defaults = UserDefaults(suiteName: "jerry.tests.\(UUID().uuidString)")!
        let settings = ServerSettings(defaults: defaults)
        XCTAssertEqual(settings.baseURL?.absoluteString, "https://macbook-3.tail6ed71f.ts.net")
        settings.baseURLString = "https://other.example.ts.net"
        XCTAssertEqual(settings.baseURL?.host(), "other.example.ts.net")
    }

    func testBaseURLPersistsButNeverTheToken() {
        let defaults = UserDefaults(suiteName: "jerry.tests.\(UUID().uuidString)")!
        let settings = ServerSettings(defaults: defaults)
        settings.baseURLString = "  https://mac.example.ts.net  "
        XCTAssertEqual(settings.baseURL?.absoluteString, "https://mac.example.ts.net")
        XCTAssertFalse(defaults.dictionaryRepresentation().values.contains { ($0 as? String)?.lowercased().contains("token") == true })
    }
}

final class TokenStoreTests: XCTestCase {
    func testKeychainRoundTrip() throws {
        let store = KeychainTokenStore(service: "com.devpatel.jerry.tests.\(UUID().uuidString)", account: "t")
        defer { store.deleteToken() }
        XCTAssertNil(store.readToken())
        try store.saveToken("one")
        XCTAssertEqual(store.readToken(), "one")
        try store.saveToken("two")
        XCTAssertEqual(store.readToken(), "two")
        store.deleteToken()
        XCTAssertNil(store.readToken())
    }
}
