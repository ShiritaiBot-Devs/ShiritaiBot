-- A family is identified by its first user message. Only the selected path is
-- visible. Parking a suffix leaves its already hidden child branches untouched.
CREATE TABLE IF NOT EXISTS web_versions (
  seq INTEGER PRIMARY KEY, family INTEGER NOT NULL, session TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS web_versions_session ON web_versions(session,family,seq);

CREATE TABLE IF NOT EXISTS web_hidden (
  seq INTEGER PRIMARY KEY, root INTEGER NOT NULL, turn TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS web_hidden_root ON web_hidden(root);
CREATE INDEX IF NOT EXISTS web_hidden_turn ON web_hidden(turn);

CREATE VIEW IF NOT EXISTS active_messages AS
  SELECT * FROM messages m WHERE NOT EXISTS (SELECT 1 FROM web_hidden h WHERE h.seq=m.seq);

-- Save derived session state alongside the path that produced it.
CREATE TABLE IF NOT EXISTS web_branch_state (
  root INTEGER NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL, scope TEXT NOT NULL,
  data TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
  PRIMARY KEY(root,kind,id)
);
CREATE INDEX IF NOT EXISTS messages_session_turn ON messages(session,turn,seq);
