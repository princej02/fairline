// Typed client for the Fairline API. Types mirror py/src/fairline/api/schemas.py.

export type StrategyName = "model_beats_ref" | "reference" | "model" | "model_no_disagree";

export interface StrategyInfo {
  name: StrategyName;
  label: string;
  description: string;
}

export interface Settings {
  pools: Record<string, string[]>;
  bettable_books: string[];
  reference_books: string[];
  kelly_fraction: number;
  max_stake_pct: number;
  max_match_exposure_pct: number;
  max_slate_exposure_pct: number;
  min_ev: number;
  max_odds: number;
  devig_method: string;
  bankroll: number;
  currency: string;
  strategies: StrategyInfo[];
  default_strategy: StrategyName;
}

export interface Band {
  lo: number;
  hi: number;
  conservative: number;
  interval: number;
}

export interface BoardRow {
  event_id: number;
  label: string;
  competition: string | null;
  starts_at: string;
  decision_ts: string;
  live: boolean;
  market: string;
  line: number | null;
  selection: string;
  bookmaker: string;
  odds_ts: string;
  price: number;
  effective_price: number;
  p_model: number;
  p_ref: number | null;
  ref_book: string | null;
  ref_note: string | null; // e.g. "derived from 3.0 (draw fit +0.4%)": computed, not quoted
  p_bet: number;
  ev_strategy: number;
  ev_model: number;
  ev_vs_ref: number | null;
  ev_conservative: number | null;
  band: Band | null;
  home_effective_matches: number | null;
  away_effective_matches: number | null;
  cold_start: boolean;
  stake_pct: number;
  stake_amount: number;
  capped_by: string[];
  flags: string[];
}

export interface Board {
  pool: string;
  date: string;
  strategy: StrategyName;
  bands: boolean;
  rows: BoardRow[];
  evaluated_prices: number;
  skipped_snapshots: Record<string, number>;
  notes: string[];
}

export interface Matchday {
  date: string;
  matches: number;
}

export interface OddsPoint {
  ts: string;
  price: number;
  is_closing: boolean;
  ts_estimated: boolean;
}

export interface OddsSeries {
  bookmaker: string;
  selection: string;
  is_reference: boolean;
  points: OddsPoint[];
}

export interface EventDetail {
  event_id: number;
  label: string;
  competition: string;
  season: string;
  starts_at: string;
  home: string;
  away: string;
  home_goals: number | null;
  away_goals: number | null;
  model: Record<string, number>;
  model_as_of: string | null;
  rates: { lambda_home: number; lambda_away: number; rho: number } | null;
  close_fair: Record<string, number>;
}

export interface AccaLegIn {
  event_id: number;
  market: "1X2" | "OU" | "BTTS";
  selection: string;
  price: number;
  line: number | null;
  bookmaker: string;
  label?: string;
}

export interface AccaOut {
  ok: boolean;
  legs: { event_id: number; market: string; selection: string; line: number | null; price: number; p_model: number; ev: number; drags: boolean }[];
  p_joint: number | null;
  p_naive: number;
  combined_price: number | null;
  ev: number | null;
  kelly_full: number;
  suggested_stake_pct: number;
  compounded_margin: number | null;
  same_match_fair_odds: Record<string, number>;
  warnings: string[];
  blocked: string[];
}

export interface BetLegIn {
  event_id: number;
  market: "1X2" | "OU" | "DC" | "DNB" | "BTTS";
  selection: string;
  price: number;
  line: number | null;
  p_model?: number | null;
}

export interface BetIn {
  legs: BetLegIn[];
  bookmaker: string;
  stake: number;
  placed_at: string;
  strategy?: string | null;
  source: "board" | "manual";
  suggested_stake_pct?: number | null;
  notes?: string | null;
  is_test?: boolean;
}

export interface BetLeg {
  leg_no: number;
  event_id: number;
  label: string;
  market: string;
  line: number | null;
  selection: string;
  price: number | null; // null for a combo's legs: the ticket has one price
  effective_price: number | null;
  ref_book: string | null;
  ref_fair_prob: number | null;
  execution_edge: number | null;
  close_fair_prob: number | null;
  clv: number | null;
  result: string | null;
  ref_source_line: number | null; // placement reference derived from this line (null = quoted)
  close_source_line: number | null;
  clv_note: string | null; // why CLV is empty: no like-for-like close
}

export interface Bet {
  id: number;
  placed_at: string;
  bookmaker: string | null;
  stake: number;
  price: number;
  status: string;
  pnl: number | null;
  strategy: string | null;
  source: string;
  suggested_stake_pct: number | null;
  notes: string | null;
  is_test: boolean;
  legs: BetLeg[];
  combo: ComboOut | null;
}

/** A same-match Bet Builder. Chances come from a score grid fitted to Pinnacle: estimates, not market prices. */
export interface ComboOut {
  family: "result_ou" | "result_btts";
  experimental: boolean | null;
  p_ref: number | null;
  execution_edge: number | null;
  source_line: number | null;
  close_p: number | null;
  close_source_line: number | null;
  clv: number | null;
  clv_note: string | null;
}

export interface ComboIn {
  event_id: number;
  family: "result_ou" | "result_btts";
  result: "home" | "draw" | "away";
  other: "over" | "under" | "yes" | "no";
  price: number;
  bookmaker: string;
  stake: number;
  placed_at: string;
  notes: string | null;
  is_test: boolean;
}

export interface CI {
  mean: number;
  lo: number;
  hi: number;
  n: number;
  positive_share: number;
}

export interface TrackerSummary {
  bets: number;
  open: number;
  settled: number;
  staked: number;
  pnl: number;
  roi: number | null;
  clv: CI | null;
  execution_edge: CI | null;
  clv_by_book: Record<string, { n: number; mean: number | null }>;
}

export interface EvidenceTest {
  strategy: string;
  rules: string;
  kind: "clv" | "profit";
  e: number;
  peak: number;
  threshold: number;
  reached_on: string | null;
  slates: number;
  bets: number;
  waiting: number;
  path: { day: string; e: number }[];
  left_out: Record<string, number>;
}

export type Freshness = "fresh" | "ageing" | "stale" | "none";

export interface LineSuggestion {
  event_id: number;
  label: string;
  competition: string;
  starts_at: string;
  market: "1X2" | "OU";
  line: number | null;
  selection: string;
  bookmaker: string;
  price: number;
  effective_price: number;
  ref_book: string;
  p_ref: number;
  ev: number;
  stake_pct: number;
  stake_amount: number;
  capped_by: string[];
  polled_at: string;
  book_updated_at: string;
  freshness: Freshness;
}

export interface LineCombo {
  family: "result_ou" | "result_btts";
  result: "home" | "draw" | "away";
  other: "over" | "under" | "yes" | "no";
  p: number;
  p_independent: number;
  break_even: number;
  min_price: number;
  experimental: boolean;
}

export interface LineMatch {
  event_id: number;
  label: string;
  competition: string;
  starts_at: string;
  polled_at: string | null;
  freshness: Freshness;
  source_line: number | null;
  max_gap: number | null;
  combos: LineCombo[];
  no_combos: string | null;
}

export interface TypedPrice { event_id: number; family: LineCombo["family"]; result: LineCombo["result"]; other: LineCombo["other"]; price: number }

export interface ComboPick extends TypedPrice {
  label: string;
  competition: string;
  starts_at: string;
  polled_at: string;
  p: number;
  p_cautious: number;
  min_price: number;
  stake_pct: number;
  stake_amount: number;
  capped_by: string[];
  instead_of_single: boolean;
}

export interface Lines {
  stake_round_to: number;
  combo_picks: ComboPick[];
  now: string;
  fresh_minutes: number;
  stale_minutes: number;
  combo_margin: number;
  min_ev: number;
  suggestions: LineSuggestion[];
  matches: LineMatch[];
  next_polls: { at: string; competition: string; kind: string }[];
}

export interface BacktestListItem {
  id: number;
  started_at: string;
  pools: string[];
  first: string;
  last: string;
}

export interface CalibrationBin {
  lo: number;
  hi: number;
  n: number;
  mean_p: number;
  observed: number;
  ci_lo: number;
  ci_hi: number;
}

export interface BettingRow {
  strategy: string;
  bets: number;
  hit: number;
  avg_odds: number;
  mean_ev: number;
  flat_roi: number;
  flat_roi_ci: string;
  clv: number;
  clv_ci: string;
  beat_close: number;
  kelly_roi: number;
  kelly_roi_ci: string;
  bankroll_x: number;
  max_dd: number;
  slate_cap_rate: number;
  avg_stake: number;
}

export interface ProbabilityRow {
  market: string;
  source: string;
  matches: number;
  log_loss: number;
  log_loss_ci: string;
  brier: number;
  minus_close?: string | null;
}

export interface Backtest {
  id: number;
  started_at: string;
  config: { pools: string[]; first: string; last: string; offset_hours: number; [k: string]: unknown };
  metrics: {
    betting: BettingRow[];
    probability: ProbabilityRow[];
    calibration?: Record<string, CalibrationBin[]>;
    per_season?: { strategy: string; season: string; bets: number; flat_roi: number; clv: number | null }[];
    blend_weights?: Record<string, number>;
  };
}

export interface AssistantStatus { available: boolean; reason: string | null; model: string; spent_usd: number; cap_usd: number }

export interface AssistantLeg {
  event_id: number;
  match: string;
  kickoff: string;
  market: "1X2" | "OU" | "DC" | "DNB" | "BTTS";
  line: number | null;
  selection: string;
  ai_chance: number;
  sharp_chance: number;
  reason: string;
  best_price: number | null; // null: we have no bookmaker price, you check it
  best_book: string | null;
  prices: Record<string, number>;
  odds_checked: string;
  flagged: boolean;
  chance_source: "pinnacle" | "score_grid";
  fair_odds: number | null;
  result: "won" | "lost" | "void" | null; // filled in as soon as the match is decided
}

export interface AssistantPick {
  kind: "big" | "short";
  summary: string;
  bookmaker: string | null;
  price: number | null;
  ai_chance: number;
  sharp_chance: number;
  legs: AssistantLeg[];
  result: "won" | "lost" | "void" | null;
  settled_price: number | null;
}

export interface AssistantRun {
  id: number;
  ran_at: string;
  trigger: "schedule" | "manual" | "replacement";
  status: "running" | "ok" | "failed";
  problem: string | null;
  cost_usd: number;
  picks: AssistantPick[];
  files_used: string[]; // names of the research files this run read
  kinds: string[]; // the accas it was asked for; a replacement asks only for those that lost
}

export interface AssistantSingle {
  event_id: number;
  match: string;
  kickoff: string;
  market: "1X2" | "OU";
  line: number | null;
  selection: string;
  bookmaker: string;
  price: number;
  sharp_chance: number;
  value: number;
  stake_amount: number;
  stake_pct: number;
  polled_at: string;
}

export interface AssistantGameweek {
  competition: string;
  gameweek: string;
  round: string | null;
  first_kickoff: string;
  run_at: string;
  matches: number;
  notes: string;
  notes_updated_at: string | null;
  files: AssistantFile[];
  close_matches: AssistantCloseMatch[];
  runs: AssistantRun[];
  singles: AssistantSingle[];
}

export interface AssistantRecord { kind: "big" | "short"; settled: number; won: number; ai_expected: number; sharp_expected: number; profit: number }

export interface AssistantPage {
  status: AssistantStatus;
  gameweeks: AssistantGameweek[];
  record: AssistantRecord[];
  big_min_legs: number;
  notes_max_chars: number;
  files_max_chars: number;
  files: AssistantFile[]; // every upload, newest first
  close_draw: number;
}

/** A match where Pinnacle's draw chance is at least close_draw: the draw or a double chance is worth a look. */
export interface AssistantCloseMatch { event_id: number; match: string; kickoff: string; home: number; draw: number; away: number }

export interface AssistantFile { id: number; competition: string; gameweek: string; name: string; chars: number; uploaded_at: string }

export interface BoardDays { today: string; days: { date: string; matches: number; by_pool: Record<string, number> }[] }

export interface PaperPick {
  id: number;
  saved_at: string;
  event_id: number;
  match: string;
  kickoff: string;
  market: "1X2" | "OU";
  line: number | null;
  selection: string;
  bookmaker: string;
  price: number;
  sharp_chance: number;
  value: number;
  clv: number | null;
  clv_note: string | null;
  result: "won" | "lost" | "void" | null;
}

export interface PaperSummary {
  saved: number;
  settled: number;
  won: number;
  avg_clv: number | null;
  with_clv: number;
  beat_close: number | null;
  profit: number;
  since: string | null;
  picks: PaperPick[];
  checks_since: string | null;
  by_check: CheckKind[];
}

export interface CheckKind {
  kind: "window" | "extra" | "close" | string;
  checks: number;
  credits: number;
  picks: number;
  per_credit: number | null;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { ...init, headers: { "content-type": "application/json", ...init?.headers } });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {}
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

const qs = (p: Record<string, string | number | boolean | null | undefined>) =>
  new URLSearchParams(Object.entries(p).filter(([, v]) => v !== null && v !== undefined).map(([k, v]) => [k, String(v)])).toString();

export const api = {
  settings: () => request<Settings>("/api/settings"),
  matchdays: (pool: string) => request<Matchday[]>(`/api/matchdays?${qs({ pool })}`),
  boardDays: () => request<BoardDays>("/api/board/days"),
  board: (pool: string, date: string, strategy: StrategyName, bands: boolean) =>
    request<Board>(`/api/board?${qs({ pool, date, strategy, bands })}`),
  event: (id: number) => request<EventDetail>(`/api/events/${id}`),
  odds: (id: number, market: string) => request<OddsSeries[]>(`/api/events/${id}/odds?${qs({ market })}`),
  acca: (legs: AccaLegIn[], builder_prices: Record<number, number>) =>
    request<AccaOut>("/api/acca", { method: "POST", body: JSON.stringify({ legs, builder_prices }) }),
  bets: () => request<Bet[]>("/api/bets"),
  createBet: (body: BetIn) => request<Bet>("/api/bets", { method: "POST", body: JSON.stringify(body) }),
  createCombo: (body: ComboIn) => request<Bet>("/api/bets/combo", { method: "POST", body: JSON.stringify(body) }),
  refreshBets: () => request<{ clv_filled: number; settled: number }>("/api/bets/refresh", { method: "POST" }),
  voidBet: (id: number) => request<Bet>(`/api/bets/${id}/void`, { method: "POST" }),
  trackerSummary: () => request<TrackerSummary>("/api/tracker/summary"),
  lines: (typed: TypedPrice[] = []) =>
    request<Lines>("/api/lines", { method: "POST", body: JSON.stringify({ typed }) }),
  assistant: () => request<AssistantPage>("/api/assistant"),
  saveNotes: (competition: string, gameweek: string, body: string) =>
    fetch("/api/assistant/notes", { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify({ competition, gameweek, body }) }).then(async (r) => {
      if (!r.ok) throw new ApiError(r.status, (await r.json().catch(() => ({}))).detail ?? r.statusText);
    }),
  addResearchFile: (competition: string, gameweek: string, name: string, body: string) =>
    request<AssistantFile>("/api/assistant/files", { method: "POST", body: JSON.stringify({ competition, gameweek, name, body }) }),
  researchFile: (id: number) => request<{ id: number; body: string }>(`/api/assistant/files/${id}`),
  removeResearchFile: (id: number) =>
    fetch(`/api/assistant/files/${id}`, { method: "DELETE" }).then(async (r) => {
      if (!r.ok) throw new ApiError(r.status, (await r.json().catch(() => ({}))).detail ?? r.statusText);
    }),
  runAssistant: (competition: string, gameweek: string) =>
    request<AssistantPage>("/api/assistant/run", { method: "POST", body: JSON.stringify({ competition, gameweek }) }),
  trackerEvidence: () => request<EvidenceTest[]>("/api/tracker/evidence"),
  paper: () => request<PaperSummary>("/api/paper"),
  reviewMonths: () => request<string[]>("/api/review/months"),
  review: (month: string) => request<Review>(`/api/review?month=${month}`),
  backtests: () => request<BacktestListItem[]>("/api/backtests"),
  backtest: (id: number) => request<Backtest>(`/api/backtests/${id}`),
};

// ---------------------------------------------------------------- P3.4 monthly review

export interface ReviewStrategy {
  strategy: string; bets: number; open: number; won: number; lost: number; void: number; settled: number;
  staked: number; pnl: number; roi: number | null; with_clv: number; avg_clv: number | null; beat_close: number | null;
  estimated: boolean; // Bet Builders: CLV from a score grid, not a market price
}
export interface ReviewAiKind { kind: string; suggested: number; settled: number; won: number; ai_expected: number; sharp_expected: number; profit: number }
export interface ReviewTest { strategy: string; kind: string; e: number; peak: number; bets: number; slates: number; verdict: string }
export interface Review {
  month: string; start: string; end: string; complete: boolean; elapsed: number;
  bets: { by_strategy: ReviewStrategy[]; words: string[] };
  paper: { saved: number; settled: number; won: number; avg_clv: number | null; with_clv: number; beat_close: number | null; profit: number; words: string[] };
  ai: { runs: number; failed: number; cost_usd: number; by_kind: ReviewAiKind[]; words: string[] };
  costs: { odds_used: number; odds_budget: number; by_kind: { kind: string; checks: number; credits: number }[]; extra_budget: number; ai_spent_usd: number; ai_cap_usd: number };
  evidence: { tests: ReviewTest[]; threshold: number; words: string[] };
}
