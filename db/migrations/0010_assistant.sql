-- P3.A AI acca suggestions. Your research notes, each run, and each suggested acca, scored after the matches.

CREATE TABLE assistant_note (
  competition  TEXT NOT NULL,
  gameweek     TEXT NOT NULL,                -- e.g. "2026-27:14"
  body         TEXT NOT NULL,
  updated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (competition, gameweek)
);

CREATE TABLE assistant_run (
  id             BIGSERIAL PRIMARY KEY,
  competition    TEXT NOT NULL,
  gameweek       TEXT NOT NULL,
  first_kickoff  TIMESTAMPTZ NOT NULL,
  ran_at         TIMESTAMPTZ NOT NULL,
  trigger        TEXT NOT NULL CHECK (trigger IN ('schedule', 'manual')),
  status         TEXT NOT NULL CHECK (status IN ('running', 'ok', 'failed')),
  problem        TEXT,
  model          TEXT,
  cost_usd       NUMERIC(12, 6) NOT NULL DEFAULT 0,
  notes_used     TEXT                          -- the notes exactly as sent
);
-- at most one automatic run per gameweek
CREATE UNIQUE INDEX assistant_run_schedule_once ON assistant_run (competition, gameweek) WHERE trigger = 'schedule';

CREATE TABLE assistant_pick (
  id            BIGSERIAL PRIMARY KEY,
  run_id        BIGINT NOT NULL REFERENCES assistant_run(id) ON DELETE CASCADE,
  kind          TEXT NOT NULL CHECK (kind IN ('big', 'short')),
  summary       TEXT NOT NULL,
  bookmaker     TEXT,                          -- NULL when no one bookmaker priced every leg
  price         DOUBLE PRECISION,              -- combined, at that bookmaker
  ai_chance     DOUBLE PRECISION NOT NULL,     -- the AI's chances multiplied
  sharp_chance  DOUBLE PRECISION NOT NULL,     -- Pinnacle's fair chances multiplied
  legs          JSONB NOT NULL,
  result        TEXT CHECK (result IN ('won', 'lost', 'void')),
  settled_price DOUBLE PRECISION,              -- after void legs are taken out
  settled_at    TIMESTAMPTZ
);
CREATE INDEX assistant_pick_open_idx ON assistant_pick (id) WHERE result IS NULL;
