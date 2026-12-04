import Foundation
import Observation

@MainActor
@Observable
final class ActivityStore {
    enum Connection: Equatable {
        case connecting
        case connected
        case offline(String)
        case unauthorized
        case noToken
    }

    private(set) var submissions: [Submission] = []
    private(set) var openQuestions: [InboxQuestion] = []
    private(set) var events: [CalendarProposal] = []
    /// Nil until the first answer, and for services that predate `/v1/email/status`.
    private(set) var emailStatus: EmailStatus?
    private(set) var connection: Connection = .connecting
    private(set) var lastUpdated: Date?
    private(set) var tokenSource: MacConfig.TokenSource?
    /// True when the service predates `/v1/activity`; only saved records can be listed then.
    private(set) var legacyService = false
    private(set) var unseenCount = 0

    var pollInterval: Duration = .seconds(3)

    private var baseline: Int?
    private var seen: Set<Int> = []
    private var loop: Task<Void, Never>?
    private let makeClient: () -> (client: APIClient, source: MacConfig.TokenSource?)?

    init(makeClient: (() -> (client: APIClient, source: MacConfig.TokenSource?)?)? = nil) {
        self.makeClient = makeClient ?? {
            guard let found = MacConfig.loadToken() else { return nil }
            return (APIClient(baseURL: MacConfig.baseURL, token: found.token), found.source)
        }
    }

    func start() {
        guard loop == nil else { return }
        loop = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refresh()
                try? await Task.sleep(for: self?.pollInterval ?? .seconds(3))
            }
        }
    }

    func stop() {
        loop?.cancel()
        loop = nil
    }

    func isUnseen(_ submission: Submission) -> Bool {
        guard let baseline else { return false }
        return submission.id > baseline && !seen.contains(submission.id)
    }

    func markSeen(_ id: Int) {
        seen.insert(id)
        recount()
    }

    func markAllSeen() {
        seen.formUnion(submissions.map(\.id))
        recount()
    }

    func submission(id: Int?) -> Submission? {
        guard let id else { return nil }
        return submissions.first { $0.id == id }
    }

    func submission(forRecord recordId: Int) -> Submission? {
        submissions.first { $0.recordId == recordId }
    }

    func refresh() async {
        guard let made = makeClient() else {
            connection = .noToken
            return
        }
        let client = made.client
        tokenSource = made.source
        do {
            let loaded = try await fetch(client)
            apply(loaded)
            emailStatus = try? await client.emailStatus()
            connection = .connected
            lastUpdated = Date()
        } catch let error as APIError {
            switch error {
            case .unauthorized: connection = .unauthorized
            case .notConfigured: connection = .noToken
            case .network(let message): connection = .offline(message)
            default: connection = .offline(error.localizedDescription)
            }
        } catch {
            connection = .offline(error.localizedDescription)
        }
    }

    private struct Loaded {
        var submissions: [Submission]
        var questions: [InboxQuestion]
        var events: [CalendarProposal]
        var legacy: Bool
    }

    /// Requests run one after another on purpose: it keeps the load on the service trivial and
    /// older service builds cannot serve parallel requests reliably.
    private func fetch(_ client: APIClient) async throws -> Loaded {
        var legacy = false
        var items: [Submission]
        do {
            items = try await client.activity(limit: 300).items
        } catch APIError.server(let status, _) where status == 404 {
            legacy = true
            items = try await Self.legacySubmissions(client)
        }
        let questions = try await client.inbox(status: "open")
        var events: [CalendarProposal] = []
        for state in ["pending_write", "synced", "declined"] {
            events += try await client.events(state: state)
        }
        return Loaded(submissions: items, questions: questions, events: events, legacy: legacy)
    }

    static func legacySubmissions(_ client: APIClient) async throws -> [Submission] {
        let bundles = try await client.syncWindow(days: 365)
        return bundles.sorted { $0.record.id > $1.record.id }.map { bundle in
            Submission(
                id: bundle.record.id,
                submittedAt: bundle.record.submittedAt ?? "",
                sourceType: "text",
                status: "stored",
                recordId: bundle.record.id,
                record: bundle
            )
        }
    }

    private func apply(_ loaded: Loaded) {
        submissions = loaded.submissions
        openQuestions = loaded.questions
        events = loaded.events.sorted { $0.startAt < $1.startAt }
        legacyService = loaded.legacy
        if baseline == nil { baseline = submissions.map(\.id).max() ?? 0 }
        recount()
    }

    private func recount() {
        unseenCount = submissions.filter(isUnseen).count
    }
}
