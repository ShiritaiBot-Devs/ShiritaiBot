CREATE TABLE IF NOT EXISTS watch_jobs (
    seq INTEGER PRIMARY KEY,
    watch_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    receipt TEXT NOT NULL,
    payload BLOB NOT NULL,
    UNIQUE(watch_id, stage, receipt)
);
CREATE INDEX IF NOT EXISTS watch_jobs_fifo ON watch_jobs(watch_id, stage, seq);

CREATE TABLE IF NOT EXISTS watch_samples (
    watch_id TEXT PRIMARY KEY,
    sample TEXT NOT NULL
);
INSERT OR IGNORE INTO watch_samples(watch_id, sample)
    SELECT id, json_extract(data, '$.replay_sample') FROM records
    WHERE kind='watch' AND json_type(data, '$.replay_sample')='text';
UPDATE records SET data=json_remove(data, '$.replay_sample')
    WHERE kind='watch' AND json_type(data, '$.replay_sample') IS NOT NULL;
