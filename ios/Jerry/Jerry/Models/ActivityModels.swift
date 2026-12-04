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
