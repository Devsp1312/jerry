-- One row per submission, so a viewer can list everything that was sent, including the
-- submissions that produced no record. Privacy: this table never holds submitted text.
-- `preview` is only ever filled for greetings and questions (deterministically classified,
-- already passed through the exclusion gate); receipts and notes get facts in `records` only.
CREATE TABLE submissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    submitted_at TEXT NOT NULL,
    source_type TEXT NOT NULL,
    status TEXT NOT NULL
        CHECK (status IN ('stored', 'nothing_to_record', 'question', 'skipped_excluded', 'error')),
    record_id INTEGER REFERENCES records (id) ON DELETE SET NULL,
    note TEXT,
    preview TEXT,
    input_chars INTEGER,
    error_kind TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_submissions_record_id ON submissions (record_id);

INSERT INTO submissions (submitted_at, source_type, status, record_id, created_at)
SELECT submitted_at, source_type, 'stored', id, created_at
FROM records WHERE deleted_at IS NULL ORDER BY id;
