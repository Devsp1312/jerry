import XCTest
@testable import Jerry

struct NoCalendar: CalendarWriting {
    func addEvent(title: String, day: Date, notes: String?) async throws -> String { "EK-STUB" }
}

@MainActor
final class AppModelTests: XCTestCase {
    private func makeModel(_ transport: StubTransport) throws -> AppModel {
        let defaults = UserDefaults(suiteName: "jerry.tests.\(UUID().uuidString)")!
        return AppModel(
            settings: ServerSettings(defaults: defaults),
            tokens: InMemoryTokenStore(token: "stub-token"),
            cache: try FactCache(),
            calendar: NoCalendar(),
            transport: transport,
            pendingReports: PendingReports(defaults: defaults))
    }

    /// An older Mac service answers the old routes but returns 404 for /v1/events and /v1/sync.
    private func oldServer(failFirst: Bool = false) -> StubTransport {
        let state = Counter()
        return StubTransport { request in
            if failFirst && state.next() == 1 { throw URLError(.notConnectedToInternet) }
            switch request.url!.path {
            case "/v1/inbox": return StubTransport.json(["questions": []])
            case "/v1/search": return StubTransport.json(["query": "", "results": []])
            default: return StubTransport.json(["detail": "Not Found"], status: 404)
            }
        }
    }

    func testMissingNewRoutesDoNotMakeTheAppOffline() async throws {
        let model = try makeModel(oldServer())
        await model.refreshInbox()
        await model.syncCache()
        XCTAssertFalse(model.isOffline)
        XCTAssertNil(model.inboxError)
        XCTAssertTrue(model.proposals.isEmpty)
        XCTAssertTrue(try XCTUnwrap(model.syncNote).contains("older than the app"))
    }

    func testOfflineClearsOnceTheMacAnswersEvenWithAnErrorStatus() async throws {
        let model = try makeModel(oldServer(failFirst: true))
        await model.refreshInbox()
        XCTAssertTrue(model.isOffline)
        await model.syncCache()
        XCTAssertFalse(model.isOffline, "a 404 reply proves the Mac is reachable")
    }

    func testRejectedTokenShowsTokenMessageNotOffline() async throws {
        let model = try makeModel(StubTransport { _ in StubTransport.json(["detail": "unauthorized"], status: 401) })
        await model.refreshInbox()
        XCTAssertFalse(model.isOffline)
        XCTAssertEqual(model.inboxError, "The Mac rejected the token. Check it in Settings.")
    }

    func testGreetingGetsFriendlyReplyNotAnError() async throws {
        let model = try makeModel(StubTransport { _ in
            StubTransport.json(["status": "nothing_to_record", "note": "Hi! Send me a receipt.", "record_id": NSNull(),
                                "warnings": [], "record": NSNull(), "answer": NSNull()])
        })
        await model.send("hi", mode: .record)
        guard case .assistant(let text)? = model.chat.last?.kind else { return XCTFail("expected a friendly reply") }
        XCTAssertEqual(text, "Hi! Send me a receipt.")
        XCTAssertFalse(model.chat.contains { if case .failure = $0.kind { return true } else { return false } })
    }

    func testQuestionInRecordModeShowsTheAnswerAndSavesNothing() async throws {
        let model = try makeModel(StubTransport { _ in
            StubTransport.json(["status": "question", "note": "That looks like a question.", "record_id": NSNull(),
                                "warnings": [], "record": NSNull(), "answer": "Your warranty ends 2027-11-20."])
        })
        await model.send("when does my headphone warranty end?", mode: .record)
        guard case .assistant(let text)? = model.chat.last?.kind else { return XCTFail("expected an answer") }
        XCTAssertTrue(text.hasPrefix("Your warranty ends 2027-11-20."))
        XCTAssertFalse(model.chat.contains { if case .fact = $0.kind { return true } else { return false } })
    }

    func test422ShowsTheMacsFriendlyMessageWithoutErrorPrefix() async throws {
        let model = try makeModel(StubTransport { _ in
            StubTransport.json(["detail": "I couldn't read a purchase out of that."], status: 422)
        })
        await model.send("some text", mode: .record)
        guard case .failure(let text)? = model.chat.last?.kind else { return XCTFail("expected failure") }
        XCTAssertEqual(text, "I couldn't read a purchase out of that.")
    }

    func testSearchWorksAgainstOldServer() async throws {
        let model = try makeModel(oldServer())
        let outcome = await model.search("anything")
        XCTAssertFalse(outcome.offline)
        XCTAssertNil(outcome.error)
        XCTAssertFalse(model.isOffline)
    }
}

final class Counter: @unchecked Sendable {
    private let lock = NSLock()
    private var n = 0
    func next() -> Int { lock.withLock { n += 1; return n } }
}
