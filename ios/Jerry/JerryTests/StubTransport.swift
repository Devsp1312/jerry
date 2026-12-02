import Foundation
@testable import Jerry

final class StubTransport: HTTPTransport, @unchecked Sendable {
    typealias Handler = (URLRequest) throws -> (Int, Data)

    private let lock = NSLock()
    private var _requests: [URLRequest] = []
    private let handler: Handler

    init(_ handler: @escaping Handler) { self.handler = handler }

    var requests: [URLRequest] { lock.withLock { _requests } }

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        lock.withLock { _requests.append(request) }
        let (status, data) = try handler(request)
        let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!
        return (data, response)
    }

    static func json(_ object: Any, status: Int = 200) -> (Int, Data) {
        (status, try! JSONSerialization.data(withJSONObject: object))
    }
}

enum Fixtures {
    static func record(id: Int, merchant: String = "Acme Store", date: String = "2026-11-20", category: String = "electronics",
                       item: String = "Widget", warranty: Bool = false) -> [String: Any] {
        [
            "record": [
                "id": id, "merchant": merchant, "category": category, "occurred_date": date,
                "submitted_at": "\(date)T12:00:00+00:00", "currency": "USD", "total": 19.99,
                "order_number": "A-\(id)", "payment_last4": "4242", "confidence": 0.9,
            ],
            "items": [["id": id * 10, "name": item, "brand": "Acme", "model": "W1", "quantity": 1, "unit_price": 19.99]],
            "warranties": warranty ? [["id": id * 10, "item_name": item, "duration_months": 12, "end_date": "2027-11-20",
                                       "source": "default", "verified": 0]] : [],
            "events": [],
            "inbox_questions": [],
        ]
    }

    static func bundle(id: Int, merchant: String = "Acme Store", date: String = "2026-11-20", category: String = "electronics",
                       item: String = "Widget", warranty: Bool = false) -> RecordBundle {
        let data = try! JSONSerialization.data(withJSONObject: record(
            id: id, merchant: merchant, date: date, category: category, item: item, warranty: warranty))
        return try! JSONCoding.decoder.decode(RecordBundle.self, from: data)
    }
}
