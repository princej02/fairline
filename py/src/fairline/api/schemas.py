"""Pydantic response/request models. They mirror the domain dataclasses one-to-one."""

from __future__ import annotations

from datetime import date as Date
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

StrategyName = Literal["model_beats_ref", "reference", "model", "model_no_disagree"]


class StrategyInfo(BaseModel):
    name: StrategyName
    label: str
    description: str


class SettingsOut(BaseModel):
    pools: dict[str, list[str]]
    bettable_books: list[str]
    reference_books: list[str]
    kelly_fraction: float
    max_stake_pct: float
    max_match_exposure_pct: float
    max_slate_exposure_pct: float
    min_ev: float
    max_odds: float
    devig_method: str
    bankroll: float
    currency: str
    strategies: list[StrategyInfo]
    default_strategy: StrategyName


class Band(BaseModel):
    lo: float
    hi: float
    conservative: float
    interval: float


class BoardRow(BaseModel):
    event_id: int
    label: str
    competition: str | None
    starts_at: datetime
    decision_ts: datetime
    live: bool  # not kicked off: priced as of now, not at the fixed decision time
    market: str
    line: float | None
    selection: str
    bookmaker: str
    odds_ts: datetime
    price: float
    effective_price: float
    p_model: float
    p_ref: float | None
    ref_book: str | None
    ref_note: str | None = None  # e.g. "derived from 3.0": the reference is computed, not quoted
    p_bet: float = Field(description="probability the chosen strategy bets on")
    ev_strategy: float
    ev_model: float
    ev_vs_ref: float | None
    ev_conservative: float | None
    band: Band | None
    home_effective_matches: float | None
    away_effective_matches: float | None
    cold_start: bool
    stake_pct: float
    stake_amount: float
    capped_by: list[str]
    flags: list[str]


class BoardOut(BaseModel):
    pool: str
    date: str
    strategy: StrategyName
    bands: bool
    rows: list[BoardRow]
    evaluated_prices: int
    skipped_snapshots: dict[str, int]
    notes: list[str]


class Matchday(BaseModel):
    date: str
    matches: int


class BoardDay(BaseModel):
    date: str
    matches: int
    by_pool: dict[str, int]


class BoardDays(BaseModel):
    today: str  # in London
    days: list[BoardDay]  # oldest first


class OddsPoint(BaseModel):
    ts: datetime
    price: float
    is_closing: bool
    ts_estimated: bool


class OddsSeries(BaseModel):
    bookmaker: str
    selection: str
    is_reference: bool
    points: list[OddsPoint]


class EventOut(BaseModel):
    event_id: int
    label: str
    competition: str
    season: str
    starts_at: datetime
    home: str
    away: str
    home_goals: int | None
    away_goals: int | None
    model: dict[str, float]  # "1X2:home" -> p, latest prediction
    model_as_of: datetime | None
    rates: dict[str, float] | None  # lambda_home, lambda_away, rho
    close_fair: dict[str, float]  # "1X2:home" -> devigged closing reference p


class AccaLegIn(BaseModel):
    event_id: int
    market: Literal["1X2", "OU", "BTTS"]
    selection: str
    price: float = Field(gt=1)
    line: float | None = None
    bookmaker: str = ""


class AccaIn(BaseModel):
    legs: list[AccaLegIn]
    builder_prices: dict[int, float] = Field(default_factory=dict)


class AccaLegOut(BaseModel):
    event_id: int
    market: str
    selection: str
    line: float | None
    price: float
    p_model: float
    ev: float
    drags: bool


class AccaOut(BaseModel):
    ok: bool
    legs: list[AccaLegOut]
    p_joint: float | None
    p_naive: float
    combined_price: float | None
    ev: float | None
    kelly_full: float
    suggested_stake_pct: float
    compounded_margin: float | None
    same_match_fair_odds: dict[int, float]
    warnings: list[str]
    blocked: list[str]


class BetLegIn(BaseModel):
    event_id: int
    market: Literal["1X2", "OU", "DC", "DNB", "BTTS"]
    selection: str
    price: float = Field(gt=1)
    line: float | None = None
    p_model: float | None = None


class BetIn(BaseModel):
    legs: list[BetLegIn] = Field(min_length=1)
    bookmaker: str
    stake: float = Field(gt=0)
    placed_at: datetime
    strategy: str | None = None
    source: Literal["board", "manual"] = "manual"
    suggested_stake_pct: float | None = None
    notes: str | None = None
    is_test: bool = False  # never counts as evidence


class BetLegOut(BaseModel):
    leg_no: int
    event_id: int
    label: str
    market: str
    line: float | None
    selection: str
    price: float | None  # None for a combo's legs: the ticket has one price
    effective_price: float | None
    ref_book: str | None
    ref_fair_prob: float | None
    execution_edge: float | None
    close_fair_prob: float | None
    clv: float | None
    result: str | None
    ref_source_line: float | None = None  # set when the placement reference was derived ("derived from 3.0")
    close_source_line: float | None = None
    clv_note: str | None = None  # why CLV is empty when no like-for-like close exists


class BetOut(BaseModel):
    id: int
    placed_at: datetime
    bookmaker: str | None
    stake: float
    price: float
    status: str
    pnl: float | None
    strategy: str | None
    source: str
    suggested_stake_pct: float | None
    notes: str | None
    is_test: bool
    legs: list[BetLegOut]
    combo: ComboOut | None = None


class ComboOut(BaseModel):
    """A same-match Bet Builder. Chances come from a score grid fitted to Pinnacle: model estimates."""

    family: Literal["result_ou", "result_btts"]
    experimental: bool | None
    p_ref: float | None  # grid chance when placed
    execution_edge: float | None
    source_line: float | None
    close_p: float | None
    close_source_line: float | None
    clv: float | None  # an estimate, not market CLV
    clv_note: str | None


class ComboIn(BaseModel):
    event_id: int
    family: Literal["result_ou", "result_btts"]
    result: Literal["home", "draw", "away"]
    other: Literal["over", "under", "yes", "no"]
    price: float = Field(gt=1, le=1000)
    bookmaker: str
    stake: float = Field(gt=0)
    placed_at: datetime
    notes: str | None = None
    is_test: bool = False


class CI(BaseModel):
    mean: float
    lo: float
    hi: float
    n: int
    positive_share: float


class TrackerSummary(BaseModel):
    bets: int
    open: int = 0
    settled: int = 0
    staked: float = 0
    pnl: float = 0
    roi: float | None = None
    clv: CI | None = None
    execution_edge: CI | None = None
    clv_by_book: dict[str, dict[str, float | int | None]] = Field(default_factory=dict)


class EvidencePoint(BaseModel):
    day: Date
    e: float


class EvidenceTest(BaseModel):
    strategy: str
    rules: str
    kind: Literal["clv", "profit"]
    e: float
    peak: float
    threshold: float
    reached_on: Date | None
    slates: int
    bets: int
    waiting: int
    path: list[EvidencePoint]
    left_out: dict[str, int]


Freshness = Literal["fresh", "ageing", "stale", "none"]


class LineSuggestion(BaseModel):
    event_id: int
    label: str
    competition: str
    starts_at: datetime
    market: Literal["1X2", "OU"]
    line: float | None
    selection: str
    bookmaker: str
    price: float
    effective_price: float
    ref_book: str
    p_ref: float
    ev: float
    stake_pct: float
    stake_amount: float
    capped_by: list[str]
    polled_at: datetime
    book_updated_at: datetime
    freshness: Freshness


class LineCombo(BaseModel):
    family: Literal["result_ou", "result_btts"]
    result: Literal["home", "draw", "away"]
    other: Literal["over", "under", "yes", "no"]
    p: float
    p_independent: float
    break_even: float
    min_price: float
    experimental: bool


class LineMatch(BaseModel):
    event_id: int
    label: str
    competition: str
    starts_at: datetime
    polled_at: datetime | None
    freshness: Freshness
    source_line: float | None
    max_gap: float | None
    combos: list[LineCombo]
    no_combos: str | None


class NextPoll(BaseModel):
    at: datetime
    competition: str
    kind: str


class TypedPrice(BaseModel):
    event_id: int
    family: Literal["result_ou", "result_btts"]
    result: Literal["home", "draw", "away"]
    other: Literal["over", "under", "yes", "no"]
    price: float = Field(gt=1, le=1000)


class LinesIn(BaseModel):
    typed: list[TypedPrice] = Field(default_factory=list, max_length=100)


class ComboPick(BaseModel):
    event_id: int
    label: str
    competition: str
    starts_at: datetime
    polled_at: datetime
    family: Literal["result_ou", "result_btts"]
    result: Literal["home", "draw", "away"]
    other: Literal["over", "under", "yes", "no"]
    p: float
    p_cautious: float
    min_price: float
    price: float
    stake_pct: float
    stake_amount: float
    capped_by: list[str]
    instead_of_single: bool


class LinesOut(BaseModel):
    now: datetime
    fresh_minutes: float
    stale_minutes: float
    combo_margin: float
    min_ev: float
    stake_round_to: float
    suggestions: list[LineSuggestion]
    combo_picks: list[ComboPick]
    matches: list[LineMatch]
    next_polls: list[NextPoll]


class BacktestListItem(BaseModel):
    id: int
    started_at: datetime
    pools: list[str]
    first: str
    last: str


class BacktestOut(BaseModel):
    id: int
    started_at: datetime
    config: dict
    metrics: dict


class AssistantStatus(BaseModel):
    available: bool
    reason: str | None
    model: str
    spent_usd: float
    cap_usd: float


class AssistantLeg(BaseModel):
    event_id: int
    match: str
    kickoff: datetime
    market: Literal["1X2", "OU", "DC", "DNB", "BTTS"]
    line: float | None
    selection: str
    ai_chance: float
    sharp_chance: float
    reason: str
    best_price: float | None  # None: no bookmaker price from us, the person checks it
    best_book: str | None
    prices: dict[str, float]
    odds_checked: datetime
    flagged: bool
    chance_source: Literal["pinnacle", "score_grid"] = "pinnacle"
    fair_odds: float | None = None
    result: Literal["won", "lost", "void"] | None = None  # filled in as soon as the match is decided


class AssistantPick(BaseModel):
    kind: Literal["big", "short"]
    summary: str
    bookmaker: str | None
    price: float | None
    ai_chance: float
    sharp_chance: float
    legs: list[AssistantLeg]
    result: Literal["won", "lost", "void"] | None
    settled_price: float | None


class AssistantRun(BaseModel):
    id: int
    ran_at: datetime
    trigger: Literal["schedule", "manual", "replacement"]
    status: Literal["running", "ok", "failed"]
    problem: str | None
    cost_usd: float
    picks: list[AssistantPick]
    files_used: list[str] = []  # names of the research files this run read
    kinds: list[str] = ["big", "short"]  # the accas it was asked for; a replacement asks only for those that lost


class AssistantSingle(BaseModel):
    event_id: int
    match: str
    kickoff: datetime
    market: Literal["1X2", "OU"]
    line: float | None
    selection: str
    bookmaker: str
    price: float
    sharp_chance: float
    value: float
    stake_amount: float
    stake_pct: float
    polled_at: datetime


class AssistantGameweek(BaseModel):
    competition: str
    gameweek: str
    round: str | None
    first_kickoff: datetime
    run_at: datetime
    matches: int
    notes: str
    notes_updated_at: datetime | None
    files: list[AssistantFile] = []
    close_matches: list[AssistantCloseMatch] = []
    runs: list[AssistantRun]
    singles: list[AssistantSingle]


class AssistantRecord(BaseModel):
    kind: Literal["big", "short"]
    settled: int
    won: int
    ai_expected: float
    sharp_expected: float
    profit: float


class AssistantPage(BaseModel):
    status: AssistantStatus
    gameweeks: list[AssistantGameweek]
    record: list[AssistantRecord]
    big_min_legs: int
    notes_max_chars: int
    files_max_chars: int
    files: list[AssistantFile]  # every upload, newest first: the history
    close_draw: float


class AssistantCloseMatch(BaseModel):
    """A match where Pinnacle's draw chance is at least close_draw."""

    event_id: int
    match: str
    kickoff: datetime
    home: float
    draw: float
    away: float


class AssistantFile(BaseModel):
    id: int
    competition: str
    gameweek: str
    name: str
    chars: int
    uploaded_at: datetime


class AssistantFileIn(BaseModel):
    competition: str
    gameweek: str
    name: str = Field(min_length=1, max_length=200)
    body: str = Field(max_length=400000)


class AssistantFileText(BaseModel):
    id: int
    body: str


class AssistantNotesIn(BaseModel):
    competition: str
    gameweek: str
    body: str = Field(max_length=200000)


class AssistantRunIn(BaseModel):
    competition: str
    gameweek: str


class PaperPick(BaseModel):
    id: int
    saved_at: datetime
    event_id: int
    match: str
    kickoff: datetime
    market: Literal["1X2", "OU"]
    line: float | None
    selection: str
    bookmaker: str
    price: float
    sharp_chance: float
    value: float
    clv: float | None
    clv_note: str | None
    result: Literal["won", "lost", "void"] | None


class CheckKind(BaseModel):
    kind: str  # window | extra | close
    checks: int
    credits: int
    picks: int  # new paper picks saved from these checks' prices
    per_credit: float | None


class PaperSummary(BaseModel):
    saved: int
    settled: int
    won: int
    avg_clv: float | None
    with_clv: int
    beat_close: float | None
    profit: float
    since: datetime | None
    picks: list[PaperPick]
    checks_since: datetime | None = None
    by_check: list[CheckKind] = []


# ---------------------------------------------------------------- P3.4 monthly review


class ReviewStrategy(BaseModel):
    strategy: str
    bets: int
    open: int
    won: int
    lost: int
    void: int
    settled: int
    staked: float
    pnl: float
    roi: float | None
    with_clv: int
    avg_clv: float | None
    beat_close: float | None
    estimated: bool  # Bet Builders: CLV from a score grid, not a market price


class ReviewBets(BaseModel):
    by_strategy: list[ReviewStrategy]
    words: list[str]


class ReviewPaper(BaseModel):
    saved: int
    settled: int
    won: int
    avg_clv: float | None
    with_clv: int
    beat_close: float | None
    profit: float
    words: list[str]


class ReviewAiKind(BaseModel):
    kind: str
    suggested: int
    settled: int
    won: int
    ai_expected: float
    sharp_expected: float
    profit: float


class ReviewAi(BaseModel):
    runs: int
    failed: int
    cost_usd: float
    by_kind: list[ReviewAiKind]
    words: list[str]


class ReviewCreditKind(BaseModel):
    kind: str
    checks: int
    credits: int


class ReviewCosts(BaseModel):
    odds_used: int
    odds_budget: int
    by_kind: list[ReviewCreditKind]
    extra_budget: int
    ai_spent_usd: float
    ai_cap_usd: float


class ReviewTest(BaseModel):
    strategy: str
    kind: str
    e: float
    peak: float
    bets: int
    slates: int
    verdict: str


class ReviewEvidence(BaseModel):
    tests: list[ReviewTest]
    threshold: float
    words: list[str]


class Review(BaseModel):
    month: str
    start: datetime
    end: datetime
    complete: bool
    elapsed: float  # share of the month gone
    bets: ReviewBets
    paper: ReviewPaper
    ai: ReviewAi
    costs: ReviewCosts
    evidence: ReviewEvidence
