-- More markets for AI acca legs: double chance, draw no bet, and over/under 1.5 and 3.5 goals. Their chances
-- come from Pinnacle's match odds (exact) or the score grid (an estimate); you type the bookmaker's price.
-- Rows are needed so these legs can be logged and settled in the tracker.

INSERT INTO market (sport_id, code, line)
SELECT s.id, m.code, m.line FROM sport s,
  (VALUES ('DC', NULL::numeric), ('DNB', NULL), ('OU', 1.5), ('OU', 3.5)) AS m(code, line)
WHERE s.code = 'football'
ON CONFLICT DO NOTHING;
