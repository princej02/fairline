-- Research files for the AI accas: .md or .txt files you upload for a league's gameweek. Each upload is
-- kept as its own row (nothing is overwritten), and each run records which files it read.

CREATE TABLE assistant_file (
  id           BIGSERIAL PRIMARY KEY,
  competition  TEXT NOT NULL,
  gameweek     TEXT NOT NULL,                -- e.g. "2026-27:14"
  name         TEXT NOT NULL,
  body         TEXT NOT NULL,
  uploaded_at  TIMESTAMPTZ NOT NULL
);
CREATE INDEX assistant_file_gw_idx ON assistant_file (competition, gameweek);

-- the files a run read, as they were: [{"id", "name", "uploaded_at", "chars"}]. Kept if a file is deleted later.
ALTER TABLE assistant_run ADD COLUMN files_used JSONB NOT NULL DEFAULT '[]';
