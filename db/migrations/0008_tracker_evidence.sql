-- P2.0: evidence you can check at any time (tracker/evidence.py).
-- is_test: never counts as evidence. rules: fingerprint of the selection rules when the bet was
-- logged, so changing the rules starts a new test instead of mixing two.
ALTER TABLE tracked_bet
  ADD COLUMN is_test BOOLEAN NOT NULL DEFAULT false,
  ADD COLUMN rules   TEXT;
UPDATE tracked_bet SET is_test = true WHERE notes LIKE 'TEST ENTRY%';
