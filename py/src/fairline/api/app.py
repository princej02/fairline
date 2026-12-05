"""Fairline API: a thin read/compute layer over Postgres and the domain modules.

Run: uv run uvicorn fairline.api.app:app --port 8000
Decision support only. No endpoint places a bet; /api/bets records bets you placed yourself.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from datetime import date as Date
from typing import Annotated

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query

from fairline import review as monthly
from fairline.api import schemas as S
from fairline.api import services as svc
from fairline.assistant import data as ai_data
from fairline.assistant import files as ai_files
from fairline.assistant import run as run_ai
from fairline.assistant import spend as ai_spend
from fairline.assistant import view as ai_view
from fairline.core import db
from fairline.core.config import Config, get_config
from fairline.edge import lines
from fairline.ingest.the_odds_api import extra
from fairline.tracker import combo, paper
from fairline.tracker import evidence as ev
from fairline.tracker import service as tracker

app = FastAPI(title="Fairline API", version="0.1.0")


def get_conn() -> Iterator[psycopg.Connection]:
    with db.connect() as conn:
        yield conn


Conn = Annotated[psycopg.Connection, Depends(get_conn)]
Cfg = Annotated[Config, Depends(get_config)]


def _pool(config: Config, pool: str) -> str:
    if pool not in config.settings.models.dixon_coles.pools:
        raise HTTPException(404, f"unknown pool {pool!r}")
    return pool


@app.get("/api/health")
def health(conn: Conn) -> dict:
    conn.execute("SELECT 1")
    return {"ok": True}


@app.get("/api/settings", response_model=S.SettingsOut)
def settings(config: Cfg):
    return svc.settings_out(config)


@app.get("/api/matchdays", response_model=list[S.Matchday])
def matchdays(conn: Conn, config: Cfg, pool: str = "ENG", season: str | None = None):
    return svc.matchdays(conn, config, _pool(config, pool), season)


@app.get("/api/board/days", response_model=S.BoardDays)
def board_days(conn: Conn, config: Cfg):
    return svc.board_days(conn, config, datetime.now(UTC))


@app.get("/api/board", response_model=S.BoardOut)
def board(
    conn: Conn,
    config: Cfg,
    date: Date,
    pool: str = "ENG",
    strategy: S.StrategyName = svc.DEFAULT_STRATEGY,
    offset_hours: Annotated[float, Query(ge=0, le=48)] = 2.0,
    bands: bool = False,
):
    return svc.board(conn, config, _pool(config, pool), date.isoformat(), strategy, offset_hours, bands)


@app.get("/api/events/{event_id}", response_model=S.EventOut)
def event(event_id: int, conn: Conn, config: Cfg):
    out = svc.event(conn, config, event_id)
    if out is None:
        raise HTTPException(404, "event not found")
    return out


@app.get("/api/events/{event_id}/odds", response_model=list[S.OddsSeries])
def odds(event_id: int, conn: Conn, config: Cfg, market: str = "1X2", line: float | None = None):
    if market == "OU" and line is None:
        line = 2.5
    return svc.odds_series(conn, config, event_id, market, line)


@app.get("/api/lines", response_model=S.LinesOut)
def line_lab(conn: Conn, config: Cfg):
    return svc.lines_out(lines.build(conn, config, datetime.now(UTC)), config)


@app.post("/api/lines", response_model=S.LinesOut)
def line_lab_typed(body: S.LinesIn, conn: Conn, config: Cfg):
    """The same, with Bet Builder prices you typed in. Nothing is stored."""
    typed = [lines.TypedPrice(**t.model_dump()) for t in body.typed]
    return svc.lines_out(lines.build(conn, config, datetime.now(UTC), typed), config)


@app.post("/api/acca", response_model=S.AccaOut)
def acca(body: S.AccaIn, conn: Conn, config: Cfg):
    try:
        return svc.acca(conn, config, body)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@app.get("/api/bets", response_model=list[S.BetOut])
def list_bets(conn: Conn):
    return svc.bets(conn)


@app.post("/api/bets", response_model=S.BetOut, status_code=201)
def create_bet(body: S.BetIn, conn: Conn, config: Cfg):
    try:
        bet_id = tracker.log_bet(
            conn,
            config,
            [tracker.LegIn(lg.event_id, lg.market, lg.selection, lg.price, lg.line, lg.p_model) for lg in body.legs],
            body.bookmaker,
            body.stake,
            body.placed_at,
            body.strategy,
            body.source,
            body.suggested_stake_pct,
            body.notes,
            body.is_test,
        )
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    tracker.refresh(conn, config)
    return next(b for b in svc.bets(conn) if b.id == bet_id)


@app.post("/api/bets/combo", response_model=S.BetOut, status_code=201)
def create_combo(body: S.ComboIn, conn: Conn, config: Cfg):
    """Log a same-match Bet Builder you placed: one ticket, two legs, the price you typed."""
    try:
        bet_id = combo.log_combo(
            conn, config, body.event_id, body.family, body.result, body.other, body.price, body.bookmaker,
            body.stake, body.placed_at, body.notes, body.is_test,
        )  # fmt: skip
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    tracker.refresh(conn, config)
    return next(b for b in svc.bets(conn) if b.id == bet_id)


@app.post("/api/bets/refresh")
def refresh_bets(conn: Conn, config: Cfg) -> dict:
    return tracker.refresh(conn, config)


@app.post("/api/bets/{bet_id}/void", response_model=S.BetOut)
def void_bet(bet_id: int, conn: Conn):
    cur = conn.execute(
        "UPDATE tracked_bet SET status = 'void', pnl = 0, settled_at = now() WHERE id = %s AND status = 'open'",
        (bet_id,),
    )
    conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(409, "bet not found or not open")
    return next(b for b in svc.bets(conn) if b.id == bet_id)


@app.get("/api/tracker/summary", response_model=S.TrackerSummary)
def tracker_summary(conn: Conn):
    return tracker.summary(conn)


@app.get("/api/tracker/evidence", response_model=list[S.EvidenceTest])
def tracker_evidence(conn: Conn, config: Cfg):
    return [
        S.EvidenceTest(
            **{k: v for k, v in vars(t).items() if k != "path"},
            threshold=ev.THRESHOLD,
            path=[S.EvidencePoint(day=d, e=e) for d, e in t.path],
        )
        for t in ev.evidence(conn, config)
    ]


@app.get("/api/paper", response_model=S.PaperSummary)
def paper_summary(conn: Conn):
    since = extra.measure_since(conn)
    return paper.summary(conn) | {"checks_since": since, "by_check": extra.report(conn, since) if since else []}


@app.get("/api/backtests", response_model=list[S.BacktestListItem])
def backtests(conn: Conn):
    return svc.backtests(conn)


@app.get("/api/backtests/{run_id}", response_model=S.BacktestOut)
def backtest(run_id: int, conn: Conn):
    out = svc.backtest(conn, run_id)
    if out is None:
        raise HTTPException(404, "backtest not found")
    return out


@app.get("/api/assistant", response_model=S.AssistantPage)
def assistant_page(conn: Conn, config: Cfg):
    run_ai.settle(conn, datetime.now(UTC), config.settings.tracker.postponed_void_hours)
    return ai_view.page(conn, config, datetime.now(UTC))


@app.put("/api/assistant/notes", status_code=204)
def assistant_notes(body: S.AssistantNotesIn, conn: Conn, config: Cfg):
    try:
        run_ai.save_note(conn, config, body.competition, body.gameweek, body.body, datetime.now(UTC))
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@app.post("/api/assistant/files", response_model=S.AssistantFile, status_code=201)
def assistant_add_file(body: S.AssistantFileIn, conn: Conn, config: Cfg):
    """Upload a research file (.md or .txt) for a league's gameweek. The browser sends its text."""
    try:
        fid = ai_files.add(conn, config, body.competition, body.gameweek, body.name, body.body, datetime.now(UTC))
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return next(f for f in ai_files.listing(conn, body.competition, body.gameweek) if f["id"] == fid)


@app.get("/api/assistant/files/{file_id}", response_model=S.AssistantFileText)
def assistant_file(file_id: int, conn: Conn):
    text = ai_files.body(conn, file_id)
    if text is None:
        raise HTTPException(404, "No such file.")
    return {"id": file_id, "body": text}


@app.delete("/api/assistant/files/{file_id}", status_code=204)
def assistant_remove_file(file_id: int, conn: Conn):
    """Delete an uploaded file. Runs that already read it keep its name and the text they sent."""
    if not ai_files.remove(conn, file_id):
        raise HTTPException(404, "No such file.")


@app.get("/api/review/months", response_model=list[str])
def review_months(conn: Conn):
    """Months with anything to review, newest first."""
    return monthly.months(conn, datetime.now(UTC))


@app.get("/api/review", response_model=S.Review)
def review(conn: Conn, config: Cfg, month: Annotated[str, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]):
    """One calendar month (UTC): real bets, paper suggestions, AI accas, credits and spend, and the evidence tests."""
    return monthly.review(conn, config, month, datetime.now(UTC))


@app.post("/api/assistant/run", response_model=S.AssistantPage)
def assistant_run(body: S.AssistantRunIn, conn: Conn, config: Cfg):
    """Run the AI now for one gameweek. It costs money, within the monthly cap."""
    now = datetime.now(UTC)
    gw = ai_data.find(conn, config, body.competition, body.gameweek, now)
    if gw is None:
        raise HTTPException(404, "That gameweek has no matches still to play.")
    try:
        run_ai.run(conn, config, gw, now, "manual")
    except ai_spend.Unavailable as e:
        raise HTTPException(409, str(e)) from e
    return ai_view.page(conn, config, now)
