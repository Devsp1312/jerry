import Foundation

enum APIError: Error, Equatable, LocalizedError {
    case notConfigured
    case unauthorized
    case server(status: Int, detail: String)
    case network(String)
    case decoding(String)

    var errorDescription: String? {
        switch self {
        case .notConfigured: return "Set the Mac address and token in Settings."
        case .unauthorized: return "The Mac rejected the token. Check it in Settings."
        case .server(let status, let detail):
            return status == 422 ? detail : "Mac error \(status): \(detail)"
        case .network(let message): return "Can't reach the Mac (\(message))."
        case .decoding(let message): return "Unexpected reply from the Mac (\(message))."
        }
    }

    /// True when the failure means "the Mac is not reachable", so cached data should be used.
    var isConnectivity: Bool {
        if case .network = self { return true }
        if case .server(let status, _) = self { return status == 502 || status == 503 || status == 504 }
        return false
    }
}

protocol HTTPTransport: Sendable {
    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse)
}

extension URLSession: HTTPTransport {
    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let (data, response) = try await self.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
        return (data, http)
    }
}

struct APIClient: Sendable {
    let baseURL: URL
    let token: String?
    let transport: HTTPTransport

    static let slowTimeout: TimeInterval = 150
    static let fastTimeout: TimeInterval = 20

    init(baseURL: URL, token: String?, transport: HTTPTransport = URLSession(configuration: .ephemeral)) {
        self.baseURL = baseURL
        self.token = token
        self.transport = transport
    }

    // MARK: Endpoints

    func health() async throws -> HealthResponse {
        try await request("GET", "/healthz", authorized: false)
    }

    func submit(text: String, submittedAt: Date = Date(), timeZone: TimeZone = .current) async throws -> SubmitResponse {
        struct Body: Encodable { let text: String; let submittedAt: String; let sourceType: String }
        let body = Body(text: text, submittedAt: Self.isoString(submittedAt, timeZone: timeZone), sourceType: "text")
        return try await request("POST", "/v1/submit", body: body, timeout: Self.slowTimeout)
    }

    func ask(_ question: String) async throws -> AskResponse {
        struct Body: Encodable { let question: String }
        return try await request("POST", "/v1/ask", body: Body(question: question), timeout: Self.slowTimeout)
    }

    func inbox(status: String = "open") async throws -> [InboxQuestion] {
        let response: InboxResponse = try await request("GET", "/v1/inbox", query: [("status", status)])
        return response.questions
    }

    func answer(questionId: Int, value: String) async throws -> RecordBundle {
        struct Body: Encodable { let value: String }
        return try await request("POST", "/v1/inbox/\(questionId)/answer", body: Body(value: value))
    }

    func dismiss(questionId: Int) async throws {
        let _: StatusResponse = try await request("POST", "/v1/inbox/\(questionId)/dismiss")
    }

    func search(query: String, limit: Int = 25) async throws -> [FactSummary] {
        let response: SearchResponse = try await request(
            "GET", "/v1/search", query: [("q", query), ("limit", String(limit))])
        return response.results
    }

    func pendingEvents() async throws -> [CalendarProposal] {
        try await events(state: "pending_write")
    }

    func events(state: String) async throws -> [CalendarProposal] {
        let response: EventsResponse = try await request("GET", "/v1/events", query: [("state", state)])
        return response.events
    }

    /// Read-only log of every submission, newest first (Mac viewer; needs a service with `/v1/activity`).
    func activity(limit: Int = 200, offset: Int = 0) async throws -> ActivityResponse {
        try await request("GET", "/v1/activity", query: [("limit", String(limit)), ("offset", String(offset))])
    }

    func emailStatus() async throws -> EmailStatus {
        try await request("GET", "/v1/email/status")
    }

    func markEventSynced(id: Int, calendarEventId: String) async throws {
        struct Body: Encodable { let calendarEventId: String }
        let _: StatusResponse = try await request(
            "POST", "/v1/events/\(id)/synced", body: Body(calendarEventId: calendarEventId))
    }

    func markEventDeclined(id: Int) async throws {
        let _: StatusResponse = try await request("POST", "/v1/events/\(id)/declined")
    }

    func syncPage(days: Int, offset: Int, limit: Int = 200) async throws -> SyncResponse {
        try await request("GET", "/v1/sync", query: [
            ("days", String(days)), ("offset", String(offset)), ("limit", String(limit)),
        ])
    }

    /// Every record from the last `days` days, fetched page by page.
    func syncWindow(days: Int = 180, pageSize: Int = 200) async throws -> [RecordBundle] {
        var all: [RecordBundle] = []
        var offset = 0
        while true {
            let page = try await syncPage(days: days, offset: offset, limit: pageSize)
            all.append(contentsOf: page.records)
            offset += page.records.count
            if page.records.isEmpty || offset >= page.total { return all }
        }
    }

    // MARK: Plumbing

    private struct StatusResponse: Decodable { let status: String }
    private struct ErrorBody: Decodable { let detail: String? }

    static func isoString(_ date: Date, timeZone: TimeZone) -> String {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        formatter.timeZone = timeZone
        return formatter.string(from: date)
    }

    func makeURL(_ path: String, query: [(String, String)] = []) throws -> URL {
        guard var components = URLComponents(url: baseURL, resolvingAgainstBaseURL: false) else {
            throw APIError.notConfigured
        }
        var prefix = components.path
        while prefix.hasSuffix("/") { prefix.removeLast() }
        components.path = prefix + path
        if !query.isEmpty {
            components.queryItems = query.map { URLQueryItem(name: $0.0, value: $0.1) }
        }
        guard let url = components.url else { throw APIError.notConfigured }
        return url
    }

    private func request<Response: Decodable>(
        _ method: String,
        _ path: String,
        query: [(String, String)] = [],
        authorized: Bool = true,
        timeout: TimeInterval = APIClient.fastTimeout
    ) async throws -> Response {
        try await perform(method, path, query: query, body: Optional<Data>.none, authorized: authorized, timeout: timeout)
    }

    private func request<Response: Decodable, Body: Encodable>(
        _ method: String,
        _ path: String,
        body: Body,
        timeout: TimeInterval = APIClient.fastTimeout
    ) async throws -> Response {
        let data: Data
        do { data = try JSONCoding.encoder.encode(body) } catch { throw APIError.decoding("encoding failed") }
        return try await perform(method, path, query: [], body: data, authorized: true, timeout: timeout)
    }

    private func perform<Response: Decodable>(
        _ method: String,
        _ path: String,
        query: [(String, String)],
        body: Data?,
        authorized: Bool,
        timeout: TimeInterval
    ) async throws -> Response {
        var request = URLRequest(url: try makeURL(path, query: query), timeoutInterval: timeout)
        request.httpMethod = method
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if authorized {
            guard let token, !token.isEmpty else { throw APIError.notConfigured }
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }
        if let body {
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }

        let data: Data
        let response: HTTPURLResponse
        do {
            (data, response) = try await transport.send(request)
        } catch let error as APIError {
            throw error
        } catch {
            throw APIError.network((error as? URLError).map { Self.describe($0) } ?? error.localizedDescription)
        }

        guard (200..<300).contains(response.statusCode) else {
            if response.statusCode == 401 { throw APIError.unauthorized }
            let detail = (try? JSONDecoder().decode(ErrorBody.self, from: data))?.detail
            throw APIError.server(status: response.statusCode, detail: detail ?? "request failed")
        }
        do {
            return try JSONCoding.decoder.decode(Response.self, from: data)
        } catch {
            throw APIError.decoding(String(describing: error).prefix(120).description)
        }
    }

    private static func describe(_ error: URLError) -> String {
        switch error.code {
        case .timedOut: return "timed out"
        case .notConnectedToInternet: return "no connection"
        case .cannotFindHost, .dnsLookupFailed: return "host not found"
        case .cannotConnectToHost: return "connection refused"
        case .serverCertificateUntrusted, .secureConnectionFailed: return "TLS problem"
        default: return error.localizedDescription
        }
    }
}
