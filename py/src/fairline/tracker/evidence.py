"""Evidence of an edge that stays valid however often you look at it (an e-process).

Two tests per rule set, each against "no edge":
- clv:    R = product of effective price x fair closing probability, over the legs that stood
- profit: R = money returned / stake
E is the product over slates of 1 + lambda * (mean R - 1). If the mean of R, given everything
before the slate, is at most 1, the chance that E ever reaches 20 is at most 5% (Ville's
inequality). lambda is chosen from earlier slates only.

What keeps that true:
- A slate is every bet whose last kickoff is on the same UTC day. Days sharing a match (an acca
  and a single) are merged. Matches in different slates are assumed independent given the past.
- A slate counts only once its last day is over and its bets are settled, so no bet can join it later.
- Slates are added in date order, and the count stops at the first unfinished one, so a later
  result never rewrites an earlier step.
- Bets logged after kickoff are left out: otherwise only winners might be logged.
- One test per strategy + rules fingerprint. The 5% holds for each test, not for the best of many.
Reaching 20 is strong evidence, not proof. CLV evidence is not evidence of profit.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

import psycopg

from fairline.core.config import Config, EdgeSettings

THRESHOLD = 20.0


@dataclass(frozen=True)
class Bettor:
    """How lambda is chosen. Changing these rewrites past E values: do it before betting, not after.
    cap < 1 for profit, because a slate where everything loses has R = 0 and would end the test."""

    cap: float
    prior_mean: float  # guessed excess return, worth prior_n slates
    prior_var: float
    prior_n: float = 5.0

    def rate(self, n: int, total: float, total_sq: float) -> float:
        """From the n excess returns seen so far. Never negative: we only test for a positive edge."""
        w = self.prior_n + n
        mean = (self.prior_n * self.prior_mean + total) / w
        second = (self.prior_n * (self.prior_var + self.prior_mean**2) + total_sq) / w
        return min(max(mean / second, 0.0), self.cap)


BETTORS = {
    "clv": Bettor(cap=1.0, prior_mean=0.02, prior_var=0.01),
    "profit": Bettor(cap=0.5, prior_mean=0.02, prior_var=2.0),
}


def e_process(returns: list[float], bettor: Bettor) -> list[float]:
    """E after each slate."""
    e, total, total_sq, out = 1.0, 0.0, 0.0, []
    for n, r in enumerate(returns):
        if r < 0:
            raise ValueError("a return cannot be negative")
        x = r - 1
        e *= 1 + bettor.rate(n, total, total_sq) * x
        total, total_sq = total + x, total_sq + x * x
        out.append(e)
    return out


@dataclass
class EvBet:
    id: int
    key: tuple[str, str]  # strategy, rules
    events: frozenset[int]
    first_kickoff: datetime
    last_kickoff: datetime
    logged_at: datetime
    status: str
    is_test: bool
    void_by_hand: bool
    profit: float | None  # R; None while open
    clv: float | None  # R; None when missing or not known yet
    clv_missing: bool = False  # kicked off, and no like-for-like close will come


@dataclass
class Test:
    strategy: str
    rules: str
    kind: str
    e: float = 1.0
    peak: float = 1.0
    reached_on: date | None = None
    slates: int = 0
    bets: int = 0
    waiting: int = 0  # bets in slates not counted yet
    path: list[tuple[date, float]] = field(default_factory=list)
    left_out: dict[str, int] = field(default_factory=dict)


def slates(bets: list[EvBet]) -> list[tuple[date, list[EvBet]]]:
    """Same last-kickoff day, with days sharing a match merged. Ordered by last day."""
    parent: dict = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            x = parent[x]
        return x

    for b in bets:
        day = ("day", b.last_kickoff.astimezone(UTC).date())
        for ev in b.events:
            parent[find(("event", ev))] = find(day)
    groups: dict = defaultdict(list)
    for b in bets:
        groups[find(("day", b.last_kickoff.astimezone(UTC).date()))].append(b)
    out = [(max(b.last_kickoff.astimezone(UTC).date() for b in g), g) for g in groups.values()]
    return sorted(out, key=lambda s: s[0])


def run_test(key: tuple[str, str], kind: str, bets: list[EvBet], now: datetime) -> Test:
    t = Test(key[0], key[1], kind)
    left: dict[str, int] = defaultdict(int)
    kept = []
    for b in bets:
        if b.is_test:
            left["test"] += 1
        elif b.logged_at >= b.first_kickoff:
            left["logged_late"] += 1
        elif b.status == "void":
            left["voided_by_hand" if b.void_by_hand else "void"] += 1
        else:
            kept.append(b)
    returns: list[float] = []
    days: list[date] = []
    blocked = False
    for day, group in slates(kept):
        if kind == "clv":
            missing = sum(b.clv_missing for b in group)
            rs = [b.clv for b in group if not b.clv_missing]
        else:
            missing, rs = 0, [b.profit for b in group]
        unsettled = day >= now.astimezone(UTC).date() or any(b.status == "open" for b in group)
        blocked = blocked or unsettled or any(r is None for r in rs)
        if blocked:
            t.waiting += len(group)
            continue
        if missing:
            left["no_close"] += missing
        if rs:
            returns.append(sum(rs) / len(rs))
            days.append(day)
            t.bets += len(rs)
    t.path = list(zip(days, e_process(returns, BETTORS[kind]), strict=True))
    t.slates = len(t.path)
    for day, e in t.path:
        t.e = e
        t.peak = max(t.peak, e)
        if t.reached_on is None and e >= THRESHOLD:
            t.reached_on = day
    t.left_out = dict(left)
    return t


def rules_fingerprint(s: EdgeSettings) -> str:
    """Only the settings that decide which bets are suggested; stake sizes do not affect R."""
    fields = ("min_ev", "max_odds", "devig_method", "reference_books", "bettable_books", "betfair_commission",
              "one_per_match", "disagreement_warn")  # fmt: skip
    return hashlib.sha256(json.dumps([getattr(s, f) for f in fields]).encode()).hexdigest()[:8]


def load(conn: psycopg.Connection, config: Config, now: datetime) -> list[EvBet]:
    grace = timedelta(hours=config.settings.tracker.postponed_void_hours)
    rows = conn.execute(
        """
        SELECT b.id, b.strategy, b.rules, b.created_at, b.status, b.is_test, b.stake::float, b.pnl::float,
               l.event_id, l.kickoff_at, l.effective_price::float, l.close_fair_prob, l.clv_note, l.result,
               b.combo_family, b.price::float, b.combo_close_p, b.combo_clv_note
        FROM tracked_bet b JOIN tracked_bet_leg l ON l.bet_id = b.id ORDER BY b.id, l.leg_no
        """
    ).fetchall()
    by_bet: dict[int, list] = defaultdict(list)
    for r in rows:
        by_bet[r[0]].append(r)
    out = []
    for bid, legs in by_bet.items():
        _, strategy, rules, created, status, is_test, stake, pnl = legs[0][:8]
        kos = [lg[9] for lg in legs]
        live = [lg for lg in legs if lg[13] != "void"]
        # A missing close is final once noted, or long after kickoff.
        missing = any(lg[11] is None and (lg[12] is not None or now > lg[9] + grace) for lg in live)
        clv = None
        combo, price, combo_close, combo_note = legs[0][14:18]
        if combo:  # a Bet Builder: one estimated chance for the ticket (tracker.combo), its own test
            strategy = "combo"
            missing = combo_close is None and (combo_note is not None or now > max(kos) + grace)
            clv = None if combo_close is None or not live else price * combo_close
        elif live and all(lg[11] is not None for lg in live):
            clv = 1.0
            for lg in live:
                clv *= lg[10] * lg[11]
        out.append(
            EvBet(
                id=bid,
                key=(strategy or "manual", rules or "unrecorded"),
                events=frozenset(lg[8] for lg in legs),
                first_kickoff=min(kos),
                last_kickoff=max(kos),
                logged_at=created,
                status=status,
                is_test=is_test,
                void_by_hand=status == "void" and bool(live),
                profit=None if status == "open" or pnl is None else (stake + pnl) / stake,
                clv=clv,
                clv_missing=missing,
            )
        )
    return out


def evidence(conn: psycopg.Connection, config: Config, now: datetime | None = None) -> list[Test]:
    now = now or datetime.now(UTC)
    from fairline.tracker import paper

    groups: dict[tuple[str, str], list[EvBet]] = defaultdict(list)
    has_paper = conn.execute("SELECT to_regclass('public.paper_pick') IS NOT NULL").fetchone()[0]
    for b in load(conn, config, now) + (paper.bets(conn, config, now) if has_paper else []):
        groups[b.key].append(b)
    return [run_test(k, kind, bets, now) for k, bets in sorted(groups.items()) for kind in ("clv", "profit")]
