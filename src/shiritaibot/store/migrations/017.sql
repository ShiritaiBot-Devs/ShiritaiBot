-- Older messages have no trustworthy workspace provenance. Freeze the global
-- AUTOINCREMENT high-water mark once, including messages on inactive branches.
INSERT OR IGNORE INTO records(kind, id, data, created, updated)
SELECT 'web_prediction_epoch', 'upgrade',
       json_object('seq', COALESCE(MAX(seq), 0)), unixepoch(), unixepoch()
FROM messages;
