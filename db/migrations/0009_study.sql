-- P2.3b study helper. The helper's lookups run as a role that can only read these tables.
-- NOLOGIN: nobody can connect as it. The app switches to it with SET ROLE, so there is no new password.
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fairline_reader') THEN
    CREATE ROLE fairline_reader NOLOGIN;
  END IF;
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;
GRANT USAGE ON SCHEMA public TO fairline_reader;
GRANT SELECT ON sport, competition, season, participant, bookmaker, market, event, football_result, odds_snapshot,
  odds_derivation, prediction_rate, model_version, ingestion_run, tracked_bet, tracked_bet_leg TO fairline_reader;

-- What each paid call cost. Questions and answers are not stored.
CREATE TABLE study_call (
  id             BIGSERIAL PRIMARY KEY,
  called_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  model          TEXT NOT NULL,
  input_tokens   INT,
  output_tokens  INT,
  -- the most the call could cost until it finishes, then what it did cost
  cost_usd       NUMERIC(12, 6) NOT NULL CHECK (cost_usd >= 0),
  settled        BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE INDEX study_call_time_idx ON study_call (called_at);
