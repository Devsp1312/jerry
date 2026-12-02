import Foundation
import Observation

enum CardState: Equatable {
    case working
    case added
    case skipped
    case failed(String)
}

enum ChatMode: String, CaseIterable, Identifiable {
    case record = "Record"
    case ask = "Ask"
    var id: String { rawValue }
}

struct ChatEntry: Identifiable {
    enum Kind {
        case user(String, ChatMode)
        case assistant(String)
        case fact(FactSummary, proposals: [CalendarProposal], questionCount: Int)
        case notice(String)
        case failure(String)
    }

    let id = UUID()
    let kind: Kind
}

@MainActor
@Observable
final class AppModel {
    // Connection
    var baseURLString: String
    private(set) var hasToken: Bool
    private(set) var isOffline = false
    private(set) var lastSync: Date?
    private(set) var cachedCount = 0
    private(set) var syncing = false
    private(set) var syncNote: String?

    // Chat
    var chat: [ChatEntry] = []
    var isSending = false

    // Inbox
    private(set) var questions: [InboxQuestion] = []
    private(set) var proposals: [CalendarProposal] = []
    private(set) var inboxError: String?
    private(set) var inboxLoading = false
    var cardStates: [Int: CardState] = [:]

    private let settings: ServerSettings
    private let tokens: TokenStore
    private let cache: FactCache?
    private let calendar: CalendarWriting
    private let transport: HTTPTransport
    private let pendingReports: PendingReports

    init(
        settings: ServerSettings = ServerSettings(),
        tokens: TokenStore = KeychainTokenStore(),
        cache: FactCache? = try? FactCache.openDefault(),
        calendar: CalendarWriting = EventKitCalendarService(),
        transport: HTTPTransport = URLSession(configuration: .ephemeral),
        pendingReports: PendingReports = PendingReports()
    ) {
        self.settings = settings
        self.tokens = tokens
        self.cache = cache
        self.calendar = calendar
        self.transport = transport
        self.pendingReports = pendingReports
        baseURLString = settings.baseURLString
        hasToken = tokens.readToken()?.isEmpty == false
        lastSync = cache?.lastSync
        cachedCount = (try? cache?.count()) ?? 0
    }

    var isConfigured: Bool { settings.baseURL != nil && hasToken }

    var client: APIClient? {
        guard let url = settings.baseURL, let token = tokens.readToken(), !token.isEmpty else { return nil }
        return APIClient(baseURL: url, token: token, transport: transport)
    }

    // MARK: Settings

    func saveConnection(baseURL: String, token: String?) throws {
        _ = try ServerSettings.validate(baseURL)
        settings.baseURLString = baseURL
        baseURLString = settings.baseURLString
        if let token, !token.isEmpty {
            try tokens.saveToken(token.trimmingCharacters(in: .whitespacesAndNewlines))
        }
        hasToken = tokens.readToken()?.isEmpty == false
        isOffline = false
    }

    func forgetToken() {
        tokens.deleteToken()
        hasToken = false
    }

    func testConnection() async -> String {
        guard let url = settings.baseURL else { return ServerSettings.ValidationError.empty.localizedDescription }
        do {
            let health = try await APIClient(baseURL: url, token: nil, transport: transport).health()
            guard let client else { return "Reached Jerry \(health.version). Add the token to finish." }
            _ = try await client.inbox()
            isOffline = false
            return "Connected. Jerry \(health.version), token accepted."
        } catch let error as APIError {
            noteReachability(error)
            return error.localizedDescription
        } catch {
            return error.localizedDescription
        }
    }

    // MARK: Cache

    func syncCache() async {
        guard let client, let cache, !syncing else { return }
        syncing = true
        defer { syncing = false }
        do {
            let bundles = try await client.syncWindow(days: FactCache.windowDays)
            try cache.replaceAll(with: bundles)
            lastSync = cache.lastSync
            cachedCount = (try? cache.count()) ?? 0
            syncNote = nil
            isOffline = false
        } catch let error as APIError {
            noteReachability(error)
            if case .server(404, _) = error {
                syncNote = "This Mac's Jerry service is older than the app and has no offline sync yet. Update Jerry on the Mac."
            } else if !error.isConnectivity {
                syncNote = error.localizedDescription
            }
        } catch {
            syncNote = error.localizedDescription
        }
    }

    /// Any reply from the Mac, even an error status, proves it is reachable; only a failed
    /// connection or a gateway error marks the app offline.
    private func noteReachability(_ error: APIError) {
        isOffline = error.isConnectivity
    }

    func clearCache() {
        try? cache?.clear()
        lastSync = nil
        cachedCount = 0
    }

    /// Online results from the Mac, or the local copy when the Mac cannot be reached.
    func search(_ query: String) async -> (results: [FactSummary], offline: Bool, error: String?) {
        if let client {
            do {
                let results = try await client.search(query: query, limit: 50)
                isOffline = false
                return (results, false, nil)
            } catch let error as APIError {
                noteReachability(error)
                if !error.isConnectivity { return ([], false, error.localizedDescription) }
            } catch {
                return ([], false, error.localizedDescription)
            }
        }
        let local = (try? cache?.search(query)) ?? []
        return (local, true, client == nil ? APIError.notConfigured.localizedDescription : nil)
    }

    // MARK: Chat

    func send(_ text: String, mode: ChatMode) async {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, !isSending else { return }
        chat.append(ChatEntry(kind: .user(trimmed, mode)))
        guard let client else {
            chat.append(ChatEntry(kind: .failure(APIError.notConfigured.localizedDescription)))
            return
        }
        isSending = true
        defer { isSending = false }
        do {
            switch mode {
            case .record:
                let response = try await client.submit(text: trimmed)
                isOffline = false
                if response.isNothingToRecord {
                    chat.append(ChatEntry(kind: .assistant(response.note ?? "Nothing to record in that.")))
                } else if response.isQuestion {
                    var text = response.note ?? "That looks like a question."
                    if let answer = response.answer { text = answer + "\n\n(Not saved as a record.)" }
                    chat.append(ChatEntry(kind: .assistant(text)))
                } else if response.isSkippedExcluded {
                    chat.append(ChatEntry(kind: .notice(response.note ?? "Skipped excluded document")))
                } else if let bundle = response.record {
                    chat.append(ChatEntry(kind: .fact(
                        FactSummary(bundle: bundle),
                        proposals: bundle.events.filter { $0.syncState == "pending_write" },
                        questionCount: bundle.inboxQuestions.filter { $0.status == "open" }.count)))
                    await refreshInbox()
                    await syncCache()
                }
            case .ask:
                let response = try await client.ask(trimmed)
                isOffline = false
                chat.append(ChatEntry(kind: .assistant(response.answer)))
            }
        } catch let error as APIError {
            noteReachability(error)
            if error.isConnectivity {
                chat.append(ChatEntry(kind: .failure(offlineMessage(for: mode, question: trimmed))))
            } else {
                chat.append(ChatEntry(kind: .failure(error.localizedDescription)))
            }
        } catch {
            chat.append(ChatEntry(kind: .failure(error.localizedDescription)))
        }
    }

    /// While the Mac is unreachable, questions are answered from the local copy as a plain
    /// keyword lookup and say so; nothing is queued for later upload in phase 1.
    private func offlineMessage(for mode: ChatMode, question: String) -> String {
        switch mode {
        case .record:
            return "Can't reach the Mac, so this was not saved. Copy it and try again when you're back online."
        case .ask:
            let hits = (try? cache?.search(question, limit: 3)) ?? []
            if hits.isEmpty { return "Offline: can't reach the Mac, and nothing in your last 6 months matches." }
            let lines = hits.map { FactFormatting.oneLine($0) }.joined(separator: "\n")
            return "Offline: can't reach the Mac. Closest matches from your last 6 months:\n" + lines
        }
    }

    // MARK: Inbox

    func refreshInbox() async {
        guard let client else {
            inboxError = APIError.notConfigured.localizedDescription
            return
        }
        inboxLoading = true
        defer { inboxLoading = false }
        await flushPendingReports(client)
        do {
            questions = try await client.inbox()
            inboxError = nil
            isOffline = false
        } catch let error as APIError {
            noteReachability(error)
            inboxError = error.localizedDescription
            return
        } catch {
            inboxError = error.localizedDescription
            return
        }
        // Calendar proposals need newer Mac endpoints; an older service just has none to show.
        do {
            proposals = try await client.pendingEvents()
        } catch let error as APIError {
            noteReachability(error)
            proposals = []
            if case .server(404, _) = error { return }
            if !error.isConnectivity { inboxError = error.localizedDescription }
        } catch {
            proposals = []
        }
    }

    func answer(_ question: InboxQuestion, value: String) async -> String? {
        guard let client else { return APIError.notConfigured.localizedDescription }
        do {
            _ = try await client.answer(questionId: question.id, value: value)
            await refreshInbox()
            await syncCache()
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    func dismiss(_ question: InboxQuestion) async -> String? {
        guard let client else { return APIError.notConfigured.localizedDescription }
        do {
            try await client.dismiss(questionId: question.id)
            questions.removeAll { $0.id == question.id }
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    // MARK: Calendar (only ever runs from an explicit tap)

    func addToCalendar(_ proposal: CalendarProposal) async {
        guard let client else { cardStates[proposal.id] = .failed(APIError.notConfigured.localizedDescription); return }
        cardStates[proposal.id] = .working
        do {
            let calendarId: String
            if let existing = pendingReports.calendarId(for: proposal.id) {
                calendarId = existing
            } else {
                let day = try EventKitCalendarService.parseDay(proposal.startAt)
                calendarId = try await calendar.addEvent(
                    title: proposal.title, day: day, notes: "Added from Jerry")
                pendingReports.remember(eventId: proposal.id, calendarId: calendarId)
            }
            try await client.markEventSynced(id: proposal.id, calendarEventId: calendarId)
            pendingReports.forget(eventId: proposal.id)
            cardStates[proposal.id] = .added
            proposals.removeAll { $0.id == proposal.id }
        } catch {
            cardStates[proposal.id] = .failed(error.localizedDescription)
        }
    }

    func skip(_ proposal: CalendarProposal) async {
        guard let client else { return }
        cardStates[proposal.id] = .working
        do {
            try await client.markEventDeclined(id: proposal.id)
            cardStates[proposal.id] = .skipped
            proposals.removeAll { $0.id == proposal.id }
        } catch {
            cardStates[proposal.id] = .failed(error.localizedDescription)
        }
    }

    /// Reports events that were already written to Calendar but whose confirmation to the Mac
    /// failed, so a retry never creates a duplicate calendar entry.
    private func flushPendingReports(_ client: APIClient) async {
        for (eventId, calendarId) in pendingReports.all() {
            if (try? await client.markEventSynced(id: eventId, calendarEventId: calendarId)) != nil {
                pendingReports.forget(eventId: eventId)
            }
        }
    }
}

struct PendingReports {
    private let defaults: UserDefaults
    private let key = "jerry.pendingEventReports"

    init(defaults: UserDefaults = .standard) { self.defaults = defaults }

    func all() -> [(Int, String)] {
        (defaults.dictionary(forKey: key) as? [String: String] ?? [:]).compactMap { k, v in Int(k).map { ($0, v) } }
    }

    func calendarId(for eventId: Int) -> String? {
        (defaults.dictionary(forKey: key) as? [String: String])?[String(eventId)]
    }

    func remember(eventId: Int, calendarId: String) {
        var map = defaults.dictionary(forKey: key) as? [String: String] ?? [:]
        map[String(eventId)] = calendarId
        defaults.set(map, forKey: key)
    }

    func forget(eventId: Int) {
        var map = defaults.dictionary(forKey: key) as? [String: String] ?? [:]
        map.removeValue(forKey: String(eventId))
        defaults.set(map, forKey: key)
    }
}

enum FactFormatting {
    static func money(_ amount: Double?, currency: String?) -> String? {
        guard let amount else { return nil }
        let code = currency ?? "USD"
        return amount.formatted(.currency(code: code))
    }

    static func day(_ iso: String?) -> String? {
        guard let iso else { return nil }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        guard let date = formatter.date(from: String(iso.prefix(10))) else { return iso }
        return date.formatted(date: .abbreviated, time: .omitted)
    }

    static func oneLine(_ fact: FactSummary) -> String {
        [fact.merchant ?? "Unknown merchant", day(fact.occurredDate), money(fact.total, currency: fact.currency)]
            .compactMap { $0 }.joined(separator: " · ")
    }
}
