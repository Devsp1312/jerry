import Foundation

/// One entry of `GET /v1/activity`: a submission and, when something was stored, its facts.
/// The service never keeps the submitted text; `preview` exists only for greetings and questions.
struct Submission: Codable, Equatable, Sendable, Identifiable {
    var id: Int
    var submittedAt: String
    var sourceType: String
    var status: String
    var recordId: Int?
    var note: String?
    var preview: String?
    var inputChars: Int?
    var errorKind: String?
    var createdAt: String?
    var record: RecordBundle?
}

struct ActivityResponse: Codable, Sendable {
    var total: Int
    var latestId: Int
    var offset: Int
    var items: [Submission]
}

/// `GET /v1/email/status`: what the email worker last reported. Counts and state words only.
struct EmailStatus: Codable, Equatable, Sendable {
    struct Stats: Codable, Equatable, Sendable {
        var seen: Int?
        var ingested: Int?
        var duplicates: Int?
        var excluded: Int?
        var empty: Int?
        var failed: Int?
    }

    var state: String
    var configured: Bool
    var mailbox: String?
    var host: String?
    var folder: String?
    var pollIntervalS: Int?
    var updatedAt: String?
    var lastPollAt: String?
    var lastOkAt: String?
    var lastError: String?
    var lastErrorAt: String?
    var lastStats: Stats?
    var totals: Stats?
    var stale: Bool?
}
