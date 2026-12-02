import Foundation
import SQLite3

enum FactCacheError: Error, LocalizedError {
    case sqlite(String)
    var errorDescription: String? {
        switch self { case .sqlite(let message): return "Local cache error: \(message)" }
    }
}

/// Read-only mirror of the last ~180 days of facts for offline search.
///
/// Phase 1 keeps this deliberately simple: the whole window is replaced in one transaction on
/// every sync (no incremental cursors), each record is stored as its JSON bundle next to a
/// flattened FTS5 row, and the file lives in Application Support with complete file protection
/// and excluded from backups. It is not encrypted beyond iOS file protection (no SQLCipher yet).
final class FactCache: @unchecked Sendable {
    static let windowDays = 180

    private var db: OpaquePointer?
    private let lock = NSLock()

    /// `path` of `nil` opens an in-memory database (tests).
    init(path: String? = nil) throws {
        if sqlite3_open_v2(path ?? ":memory:", &db, SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE | SQLITE_OPEN_FULLMUTEX, nil) != SQLITE_OK {
            let message = db.map { String(cString: sqlite3_errmsg($0)) } ?? "open failed"
            sqlite3_close(db)
            throw FactCacheError.sqlite(message)
        }
        try exec("PRAGMA journal_mode = WAL")
        try exec("""
            CREATE TABLE IF NOT EXISTS facts (
                id INTEGER PRIMARY KEY,
                record_date TEXT NOT NULL,
                category TEXT,
                bundle_json BLOB NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_facts_date ON facts (record_date DESC);
            CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
                fact_id UNINDEXED, body, tokenize = 'unicode61 remove_diacritics 2'
            );
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """)
    }

    deinit { sqlite3_close(db) }

    /// Opens (creating if needed) the cache in Application Support with file protection.
    static func openDefault() throws -> FactCache {
        let fm = FileManager.default
        var dir = try fm.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
            .appendingPathComponent("Jerry", isDirectory: true)
        try fm.createDirectory(at: dir, withIntermediateDirectories: true,
                               attributes: [.protectionKey: FileProtectionType.complete])
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? dir.setResourceValues(values)
        let path = dir.appendingPathComponent("facts.sqlite").path
        let cache = try FactCache(path: path)
        try? fm.setAttributes([.protectionKey: FileProtectionType.complete], ofItemAtPath: path)
        return cache
    }

    // MARK: Public API

    var lastSync: Date? {
        lock.withLock {
            guard let value = try? scalarText("SELECT value FROM meta WHERE key = 'last_sync'"),
                  let seconds = Double(value) else { return nil }
            return Date(timeIntervalSince1970: seconds)
        }
    }

    func count() throws -> Int {
        try lock.withLock { Int(try scalarText("SELECT COUNT(*) FROM facts") ?? "0") ?? 0 }
    }

    /// Replaces the cache with `bundles`, dropping anything older than the window.
    func replaceAll(with bundles: [RecordBundle], now: Date = Date(), calendar: Calendar = .current) throws {
        let cutoff = Self.cutoffString(now: now, calendar: calendar)
        try lock.withLock {
            try exec("BEGIN IMMEDIATE")
            do {
                try exec("DELETE FROM facts; DELETE FROM facts_fts;")
                for bundle in bundles {
                    let date = bundle.record.occurredDate ?? String((bundle.record.submittedAt ?? "").prefix(10))
                    guard !date.isEmpty, date >= cutoff else { continue }
                    let json = try JSONCoding.encoder.encode(bundle)
                    try insert(id: bundle.record.id, date: date, category: bundle.record.category, json: json,
                               body: Self.searchableText(bundle))
                }
                try exec("INSERT OR REPLACE INTO meta (key, value) VALUES ('last_sync', '\(now.timeIntervalSince1970)')")
                try exec("COMMIT")
            } catch {
                try? exec("ROLLBACK")
                throw error
            }
        }
    }

    /// Facts matching every word of `query` (prefix match), best match first. A blank query
    /// lists the newest facts. `category` narrows the result.
    func search(_ query: String, category: String? = nil, limit: Int = 50) throws -> [FactSummary] {
        try lock.withLock {
            let terms = Self.terms(from: query)
            var sql: String
            var binds: [String] = []
            if terms.isEmpty {
                sql = "SELECT f.bundle_json FROM facts f"
                if let category { sql += " WHERE f.category = ?"; binds.append(category) }
                sql += " ORDER BY f.record_date DESC, f.id DESC LIMIT \(limit)"
            } else {
                sql = """
                    SELECT f.bundle_json FROM facts_fts JOIN facts f ON f.id = facts_fts.fact_id
                    WHERE facts_fts MATCH ?
                    """
                binds.append(terms.map { "\"\($0)\"*" }.joined(separator: " AND "))
                if let category { sql += " AND f.category = ?"; binds.append(category) }
                sql += " ORDER BY bm25(facts_fts), f.record_date DESC LIMIT \(limit)"
            }
            return try rows(sql, binds: binds).compactMap { data in
                (try? JSONCoding.decoder.decode(RecordBundle.self, from: data)).map(FactSummary.init(bundle:))
            }
        }
    }

    func bundle(id: Int) throws -> RecordBundle? {
        try lock.withLock {
            try rows("SELECT bundle_json FROM facts WHERE id = ?", binds: [String(id)]).first.flatMap {
                try? JSONCoding.decoder.decode(RecordBundle.self, from: $0)
            }
        }
    }

    func categories() throws -> [String] {
        try lock.withLock {
            try queryText("SELECT DISTINCT category FROM facts WHERE category IS NOT NULL ORDER BY category")
        }
    }

    func clear() throws {
        try lock.withLock { try exec("DELETE FROM facts; DELETE FROM facts_fts; DELETE FROM meta;") }
    }

    // MARK: Helpers

    static func cutoffString(now: Date, calendar: Calendar) -> String {
        let cutoff = calendar.date(byAdding: .day, value: -windowDays, to: now) ?? now
        let c = calendar.dateComponents([.year, .month, .day], from: cutoff)
        return String(format: "%04d-%02d-%02d", c.year ?? 0, c.month ?? 1, c.day ?? 1)
    }

    static func terms(from query: String) -> [String] {
        query.lowercased()
            .split(whereSeparator: { !$0.isLetter && !$0.isNumber })
            .map(String.init)
    }

    static func searchableText(_ bundle: RecordBundle) -> String {
        let r = bundle.record
        var parts: [String?] = [r.merchant, r.category, r.orderNumber, r.trackingNumber, r.paymentNetwork,
                                r.paymentLast4, r.occurredDate, r.deliveryStatus]
        for item in bundle.items { parts += [item.name, item.brand, item.model] }
        for warranty in bundle.warranties { parts += [warranty.itemName] }
        return parts.compactMap { $0 }.joined(separator: " ")
    }

    // MARK: SQLite plumbing (callers hold `lock`)

    private func exec(_ sql: String) throws {
        var error: UnsafeMutablePointer<CChar>?
        guard sqlite3_exec(db, sql, nil, nil, &error) == SQLITE_OK else {
            let message = error.map { String(cString: $0) } ?? "exec failed"
            sqlite3_free(error)
            throw FactCacheError.sqlite(message)
        }
    }

    private func insert(id: Int, date: String, category: String?, json: Data, body: String) throws {
        var statement: OpaquePointer?
        defer { sqlite3_finalize(statement) }
        guard sqlite3_prepare_v2(db, "INSERT OR REPLACE INTO facts (id, record_date, category, bundle_json) VALUES (?, ?, ?, ?)", -1, &statement, nil) == SQLITE_OK else {
            throw FactCacheError.sqlite(String(cString: sqlite3_errmsg(db)))
        }
        sqlite3_bind_int64(statement, 1, Int64(id))
        sqlite3_bind_text(statement, 2, date, -1, Self.transient)
        if let category { sqlite3_bind_text(statement, 3, category, -1, Self.transient) } else { sqlite3_bind_null(statement, 3) }
        _ = json.withUnsafeBytes { sqlite3_bind_blob(statement, 4, $0.baseAddress, Int32(json.count), Self.transient) }
        guard sqlite3_step(statement) == SQLITE_DONE else { throw FactCacheError.sqlite(String(cString: sqlite3_errmsg(db))) }

        var fts: OpaquePointer?
        defer { sqlite3_finalize(fts) }
        guard sqlite3_prepare_v2(db, "INSERT INTO facts_fts (fact_id, body) VALUES (?, ?)", -1, &fts, nil) == SQLITE_OK else {
            throw FactCacheError.sqlite(String(cString: sqlite3_errmsg(db)))
        }
        sqlite3_bind_int64(fts, 1, Int64(id))
        sqlite3_bind_text(fts, 2, body, -1, Self.transient)
        guard sqlite3_step(fts) == SQLITE_DONE else { throw FactCacheError.sqlite(String(cString: sqlite3_errmsg(db))) }
    }

    private func rows(_ sql: String, binds: [String]) throws -> [Data] {
        var statement: OpaquePointer?
        defer { sqlite3_finalize(statement) }
        guard sqlite3_prepare_v2(db, sql, -1, &statement, nil) == SQLITE_OK else {
            throw FactCacheError.sqlite(String(cString: sqlite3_errmsg(db)))
        }
        for (index, value) in binds.enumerated() {
            sqlite3_bind_text(statement, Int32(index + 1), value, -1, Self.transient)
        }
        var rows: [Data] = []
        while sqlite3_step(statement) == SQLITE_ROW {
            if let bytes = sqlite3_column_blob(statement, 0) {
                rows.append(Data(bytes: bytes, count: Int(sqlite3_column_bytes(statement, 0))))
            }
        }
        return rows
    }

    private func queryText(_ sql: String) throws -> [String] {
        var statement: OpaquePointer?
        defer { sqlite3_finalize(statement) }
        guard sqlite3_prepare_v2(db, sql, -1, &statement, nil) == SQLITE_OK else {
            throw FactCacheError.sqlite(String(cString: sqlite3_errmsg(db)))
        }
        var rows: [String] = []
        while sqlite3_step(statement) == SQLITE_ROW {
            if let text = sqlite3_column_text(statement, 0) { rows.append(String(cString: text)) }
        }
        return rows
    }

    private func scalarText(_ sql: String) throws -> String? { try queryText(sql).first }

    private static let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
}
