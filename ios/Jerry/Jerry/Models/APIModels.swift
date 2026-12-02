import Foundation

enum JSONCoding {
    static var decoder: JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    static var encoder: JSONEncoder {
        let e = JSONEncoder()
        e.keyEncodingStrategy = .convertToSnakeCase
        return e
    }
}

struct RecordFields: Codable, Equatable, Sendable {
    var id: Int
    var merchant: String?
    var category: String?
    var occurredDate: String?
    var submittedAt: String?
    var currency: String?
    var subtotal: Double?
    var tax: Double?
    var total: Double?
    var orderNumber: String?
    var paymentLast4: String?
    var paymentNetwork: String?
    var returnDeadline: String?
    var deliveryStatus: String?
    var deliveryEta: String?
    var trackingNumber: String?
    var confidence: Double?
}

struct RecordItem: Codable, Equatable, Sendable {
    var id: Int
    var name: String
    var brand: String?
    var model: String?
    var quantity: Double?
    var unitPrice: Double?
}

struct RecordWarranty: Codable, Equatable, Sendable {
    var id: Int
    var itemName: String?
    var durationMonths: Int?
    var endDate: String?
    var source: String?
    var verified: Bool?

    init(id: Int, itemName: String?, durationMonths: Int?, endDate: String?, source: String?, verified: Bool?) {
        self.id = id
        self.itemName = itemName
        self.durationMonths = durationMonths
        self.endDate = endDate
        self.source = source
        self.verified = verified
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        itemName = try c.decodeIfPresent(String.self, forKey: .itemName)
        durationMonths = try c.decodeIfPresent(Int.self, forKey: .durationMonths)
        endDate = try c.decodeIfPresent(String.self, forKey: .endDate)
        source = try c.decodeIfPresent(String.self, forKey: .source)
        if let flag = try? c.decodeIfPresent(Bool.self, forKey: .verified) {
            verified = flag
        } else if let number = try? c.decodeIfPresent(Int.self, forKey: .verified) {
            verified = number != 0
        } else {
            verified = nil
        }
    }
}

/// A calendar proposal made by the Mac. Nothing is written to Calendar until the user confirms.
struct CalendarProposal: Codable, Equatable, Sendable, Identifiable {
    var id: Int
    var recordId: Int
    var itemId: Int?
    var eventType: String
    var title: String
    var startAt: String
    var endAt: String?
    var allDay: Bool
    var calendarEventId: String?
    var syncState: String
    var recordMerchant: String?
}

struct InboxQuestion: Codable, Equatable, Sendable, Identifiable {
    var id: Int
    var recordId: Int
    var itemId: Int?
    var fieldPath: String
    var prompt: String
    var suggestedValue: String?
    var answer: String?
    var status: String
    var createdAt: String?
    var recordMerchant: String?
    var recordOccurredDate: String?
}

struct RecordBundle: Codable, Equatable, Sendable {
    var record: RecordFields
    var items: [RecordItem]
    var warranties: [RecordWarranty]
    var events: [CalendarProposal]
    var inboxQuestions: [InboxQuestion]
}

struct SubmitResponse: Codable, Equatable, Sendable {
    var status: String
    var note: String?
    var recordId: Int?
    var warnings: [String]
    var record: RecordBundle?
    var answer: String?

    var isNothingToRecord: Bool { status == "nothing_to_record" }
    var isQuestion: Bool { status == "question" }
    var isSkippedExcluded: Bool { status == "skipped_excluded" }
}

struct InboxResponse: Codable, Sendable {
    var questions: [InboxQuestion]
}

struct EventsResponse: Codable, Sendable {
    var events: [CalendarProposal]
}

struct AskResponse: Codable, Equatable, Sendable {
    var answer: String
    var recordIds: [Int]
    var usedLlm: Bool
}

struct SyncResponse: Codable, Sendable {
    var since: String
    var total: Int
    var offset: Int
    var records: [RecordBundle]
}

struct SearchResponse: Codable, Sendable {
    var query: String
    var results: [FactSummary]
}

struct HealthResponse: Codable, Sendable {
    var status: String
    var service: String
    var version: String
}

/// The flattened view of a stored record used by Search, Chat cards and the offline cache.
/// Its shape matches the `results` of `GET /v1/search`.
struct FactSummary: Codable, Equatable, Sendable, Identifiable {
    struct Item: Codable, Equatable, Sendable {
        var name: String
        var brand: String?
        var model: String?
        var quantity: Double?
    }

    struct Warranty: Codable, Equatable, Sendable {
        var item: String?
        var durationMonths: Int?
        var endDate: String?
        var source: String?
        var verified: Bool?
    }

    var id: Int
    var merchant: String?
    var category: String?
    var occurredDate: String?
    var total: Double?
    var currency: String?
    var orderNumber: String?
    var paymentLast4: String?
    var returnDeadline: String?
    var deliveryStatus: String?
    var deliveryEta: String?
    var items: [Item]
    var warranties: [Warranty]

    init(bundle: RecordBundle) {
        let r = bundle.record
        id = r.id
        merchant = r.merchant
        category = r.category
        occurredDate = r.occurredDate
        total = r.total
        currency = r.currency
        orderNumber = r.orderNumber
        paymentLast4 = r.paymentLast4
        returnDeadline = r.returnDeadline
        deliveryStatus = r.deliveryStatus
        deliveryEta = r.deliveryEta
        items = bundle.items.map { Item(name: $0.name, brand: $0.brand, model: $0.model, quantity: $0.quantity) }
        warranties = bundle.warranties.map {
            Warranty(item: $0.itemName, durationMonths: $0.durationMonths, endDate: $0.endDate,
                     source: $0.source, verified: $0.verified)
        }
    }
}
