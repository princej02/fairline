-- P3.0 paper suggestions: every Line Lab suggestion, saved once and scored after kickoff. Nothing is bet.

CREATE TABLE paper_pick (
  id                 BIGSERIAL PRIMARY KEY,
  saved_at           TIMESTAMPTZ NOT NULL,
  rules              TEXT NOT NULL,          -- tracker.evidence.rules_fingerprint at the time
  event_id           BIGINT NOT NULL REFERENCES event(id),
  kickoff_at         TIMESTAMPTZ NOT NULL,   -- as it was when saved; a later move can make it void
  market             TEXT NOT NULL,
  line               DOUBLE PRECISION,
  selection          TEXT NOT NULL,
  bookmaker          TEXT NOT NULL,
  price              DOUBLE PRECISION NOT NULL,
  effective_price    DOUBLE PRECISION NOT NULL,
  polled_at          TIMESTAMPTZ NOT NULL,   -- the odds check the price came from
  ref_book           TEXT NOT NULL,
  ref_fair_prob      DOUBLE PRECISION NOT NULL,
  ref_odds_ts        TIMESTAMPTZ NOT NULL,
  ref_source_line    DOUBLE PRECISION,       -- set when the sharp price was derived
  close_book         TEXT,
  close_fair_prob    DOUBLE PRECISION,
  close_source_line  DOUBLE PRECISION,
  clv                DOUBLE PRECISION,
  clv_note           TEXT,
  result             TEXT CHECK (result IN ('won', 'lost', 'void')),
  settled_at         TIMESTAMPTZ
);
-- one suggestion per match per rule set: the first one seen
CREATE UNIQUE INDEX paper_pick_once ON paper_pick (event_id, rules);
CREATE INDEX paper_pick_open_idx ON paper_pick (id) WHERE result IS NULL OR close_fair_prob IS NULL;
