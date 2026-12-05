-- P3.3 combos in the tracker: a same-match Bet Builder (Result + O/U 2.5, or Result + BTTS) logged as one
-- ticket at the price you typed. Its legs have no prices of their own. Its chance comes from a score grid
-- fitted to Pinnacle's match odds and goals line: a model estimate, not a market price.

INSERT INTO market (sport_id, code, line)
SELECT id, 'BTTS', NULL FROM sport WHERE code = 'football'
ON CONFLICT DO NOTHING;

ALTER TABLE tracked_bet_leg ALTER COLUMN price DROP NOT NULL;  -- NULL for a combo's legs

ALTER TABLE tracked_bet
  ADD COLUMN combo_family            TEXT CHECK (combo_family IN ('result_ou', 'result_btts')),
  ADD COLUMN combo_experimental      BOOLEAN,           -- a draw combo, or a grid fitted to a line other than 2.5
  ADD COLUMN combo_p_ref             DOUBLE PRECISION,  -- grid chance when placed
  ADD COLUMN combo_ref_ts            TIMESTAMPTZ,
  ADD COLUMN combo_source_line       NUMERIC(5, 2),     -- Pinnacle goals line the grid was fitted to
  ADD COLUMN combo_close_p           DOUBLE PRECISION,  -- grid chance at the close, same kind of line
  ADD COLUMN combo_close_source_line NUMERIC(5, 2),
  ADD COLUMN combo_clv               DOUBLE PRECISION,  -- price x close chance - 1: an estimate
  ADD COLUMN combo_clv_note          TEXT;              -- why there is no close estimate
