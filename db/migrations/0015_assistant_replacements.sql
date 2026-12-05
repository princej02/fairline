-- AI accas: when an acca loses while its gameweek still has matches to play, a 'replacement' run suggests a
-- new one from the matches not yet started. Leg results are stored in assistant_pick.legs as they come in.
ALTER TABLE assistant_run DROP CONSTRAINT assistant_run_trigger_check;
ALTER TABLE assistant_run ADD CONSTRAINT assistant_run_trigger_check
  CHECK (trigger IN ('schedule', 'manual', 'replacement'));
ALTER TABLE assistant_run ADD COLUMN kinds TEXT[] NOT NULL DEFAULT '{big,short}';  -- which accas it was asked for
