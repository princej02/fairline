"""Dagster definitions. Partitioned by (competition, season) so each season is one backfillable unit."""

from dagster import (
    AssetExecutionContext,
    Definitions,
    MaterializeResult,
    MultiPartitionKey,
    MultiPartitionsDefinition,
    RunRequest,
    ScheduleEvaluationContext,
    StaticPartitionsDefinition,
    asset,
    define_asset_job,
    schedule,
)

from fairline.core import db
from fairline.core.config import get_config, season_range
from fairline.ingest.football_data_co_uk.load import PROVIDER
from fairline.ingest.football_data_co_uk.pipeline import ingest_season

_cfg = get_config()
_fd = _cfg.settings.fdcuk
COMPETITIONS = [c.code for c in _cfg.competitions_for(PROVIDER)]
SEASONS = season_range(_fd.backfill_from, _fd.current_season)

fdcuk_partitions = MultiPartitionsDefinition(
    {"competition": StaticPartitionsDefinition(COMPETITIONS), "season": StaticPartitionsDefinition(SEASONS)}
)


@asset(partitions_def=fdcuk_partitions, group_name="ingest", compute_kind="python")
def fdcuk_season(context: AssetExecutionContext) -> MaterializeResult:
    """Results + Pinnacle/Betfair/Bet365/William Hill odds (pre-match and closing) for one season."""
    keys = context.partition_key.keys_by_dimension
    with db.connect() as conn:
        r = ingest_season(conn, keys["competition"], keys["season"])
    for w in r.warnings:
        context.log.warning(w)
    load = r.load
    return MaterializeResult(
        metadata={
            "status": r.status,
            "url": r.url,
            "matches": r.matches,
            "odds_rows_parsed": r.odds_rows_parsed,
            "events_created": load.events_created if load else 0,
            "odds_inserted": load.odds_inserted if load else 0,
            "warnings": len(r.warnings),
        }
    )


fdcuk_job = define_asset_job("fdcuk_job", selection=[fdcuk_season], partitions_def=fdcuk_partitions)


@schedule(job=fdcuk_job, cron_schedule="30 6 * * *", execution_timezone="Europe/London")
def fdcuk_current_season_daily(context: ScheduleEvaluationContext):
    """Refresh the current season for every league once a day (cache + conditional GET keep it cheap)."""
    for comp in COMPETITIONS:
        key = MultiPartitionKey({"competition": comp, "season": _fd.current_season})
        yield RunRequest(run_key=f"{key}:{context.scheduled_execution_time:%Y-%m-%d}", partition_key=key)


# ---------------------------------------------------------------- models (P1.2)
from fairline.models.football.run import run_walkforward  # noqa: E402

POOLS = list(_cfg.settings.models.dixon_coles.pools)
pool_partitions = StaticPartitionsDefinition(POOLS)


@asset(partitions_def=pool_partitions, group_name="models", compute_kind="python", deps=[fdcuk_season])
def dixon_coles_walkforward(context: AssetExecutionContext) -> MaterializeResult:
    """Weekly-refit walk-forward Dixon-Coles MLE for one country pool; persists versions + predictions."""
    with db.connect() as conn:
        out = run_walkforward(conn, get_config(), context.partition_key, persist=True)
    return MaterializeResult(metadata=out)


# ---------------------------------------------------------------- live odds (P1.1-7)
from dagster import DefaultScheduleStatus, OpExecutionContext, job, op  # noqa: E402

from fairline.ingest.the_odds_api.poll import tick  # noqa: E402
from fairline.tracker.service import refresh as _tracker_refresh  # noqa: E402

_odds = _cfg.settings.odds_api


# ---------------------------------------------------------------- tracker refresh
# Chained to the jobs that change what it reads, never on its own clock: after each result/status
# sync (as a downstream op, so a failed sync skips it), after the fdcuk refresh (run-status sensor),
# and inside the odds tick when it has just finalized closes (CLV without waiting for results).
def _refresh(context: OpExecutionContext) -> dict:
    with db.connect() as conn:
        out = _tracker_refresh(conn, get_config())
    context.log.info(f"tracker refresh: {out}")
    return out


@op
def tracker_refresh(context: OpExecutionContext, after: dict) -> dict:
    """Fill CLV and settle tracked bets. Runs only once the upstream sync op has succeeded."""
    return _refresh(context)


@op
def tracker_refresh_now(context: OpExecutionContext) -> dict:
    return _refresh(context)


@job
def tracker_refresh_job():
    tracker_refresh_now()


@op
def odds_tick(context: OpExecutionContext) -> dict:
    """Plan -> budget check -> poll -> mark closing. Free fixture calls every tick; paid calls only
    when a fixture enters a window (see ingest/the_odds_api/planner.py)."""
    with db.connect() as conn:
        rep = tick(conn, get_config())
    for w in rep.warnings:
        context.log.warning(w)
    for r in rep.polls:
        msg = f"{r.competition} {r.kind} {r.status} {r.reason} credits={r.credits} snapshots={r.snapshots}"
        (context.log.warning if r.status in ("failed", "skipped") or r.unresolved else context.log.info)(
            msg + (f" unresolved={r.unresolved}" if r.unresolved else "")
        )
    out = {"spent": rep.spent, "remaining": rep.remaining, "polls": len(rep.polls), "closing": rep.closing}
    if rep.closing.get("closed"):
        out["tracker"] = _refresh(context)
    return out


@job
def odds_tick_job():
    odds_tick()


@schedule(
    job=odds_tick_job,
    cron_schedule=f"*/{int(_odds.tick_minutes)} * * * *",
    execution_timezone="UTC",
    default_status=DefaultScheduleStatus.STOPPED,  # turning it on is the decision to spend credits
)
def odds_tick_schedule(context: ScheduleEvaluationContext):
    return RunRequest(run_key=f"odds:{context.scheduled_execution_time:%Y%m%d%H%M}")


# Live scoring: refit each pool daily so upcoming fixtures get predictions (the walk-forward stops
# at now, so nothing is fitted "as of" a future date). After the fdcuk refresh at 06:30.
walkforward_job = define_asset_job(
    "walkforward_job", selection=[dixon_coles_walkforward], partitions_def=pool_partitions
)


@schedule(job=walkforward_job, cron_schedule="0 7 * * *", execution_timezone="Europe/London",
          default_status=DefaultScheduleStatus.STOPPED)  # fmt: skip
def walkforward_daily(context: ScheduleEvaluationContext):
    for pool in POOLS:
        yield RunRequest(run_key=f"wf:{pool}:{context.scheduled_execution_time:%Y-%m-%d}", partition_key=pool)


# ---------------------------------------------------------------- fixtures (P1.1-6)
from fairline.ingest.football_data_org.sync import sync_season, sync_window  # noqa: E402


def _log_fdo(context: OpExecutionContext, rows) -> dict:
    for r in rows:
        if r.error:
            context.log.warning(f"{r.competition} {r.mode}: {r.error}")
        for d in r.disagreements:
            context.log.warning(f"{r.competition}: score disagreement {d}")
        if r.unresolved:
            context.log.warning(f"{r.competition}: unmapped team names {r.unresolved}")
    return {r.competition: {"matches": r.matches, "results": r.results, "error": r.error} for r in rows}


@op
def fdo_season_sync(context: OpExecutionContext) -> dict:
    """Whole-season fixture lists from football-data.org (one request per competition)."""
    with db.connect() as conn:
        return _log_fdo(context, sync_season(conn, get_config()))


@op
def fdo_window_sync(context: OpExecutionContext) -> dict:
    """Yesterday..tomorrow: kickoff moves, postponements, live status, results minutes after FT."""
    with db.connect() as conn:
        return _log_fdo(context, sync_window(conn, get_config()))


@job
def fdo_season_job():
    tracker_refresh(fdo_season_sync())


@job
def fdo_window_job():
    tracker_refresh(fdo_window_sync())


@schedule(job=fdo_season_job, cron_schedule="15 5 * * *", execution_timezone="Europe/London",
          default_status=DefaultScheduleStatus.STOPPED)  # fmt: skip
def fdo_season_daily(context: ScheduleEvaluationContext):
    return RunRequest(run_key=f"fdo-season:{context.scheduled_execution_time:%Y%m%d}")


@schedule(job=fdo_window_job, cron_schedule="*/15 * * * *", execution_timezone="UTC",
          default_status=DefaultScheduleStatus.STOPPED)  # fmt: skip
def fdo_window_15m(context: ScheduleEvaluationContext):
    return RunRequest(run_key=f"fdo-window:{context.scheduled_execution_time:%Y%m%d%H%M}")


from dagster import (  # noqa: E402
    DagsterRunStatus,
    DefaultSensorStatus,
    RunStatusSensorContext,
    run_status_sensor,
)


@run_status_sensor(
    run_status=DagsterRunStatus.SUCCESS,
    monitored_jobs=[fdcuk_job],
    request_job=tracker_refresh_job,
    default_status=DefaultSensorStatus.RUNNING,  # free and idempotent: nothing to opt into
)
def tracker_after_fdcuk(context: RunStatusSensorContext):
    """football-data.co.uk is the only result source for ESP2/GER2/FRA2: settle as soon as it lands."""
    return RunRequest(run_key=f"tracker:{context.dagster_run.run_id}")


# ---------------------------------------------------------------- AI accas (P3.A)
from fairline.assistant import run as _assistant  # noqa: E402


@op
def assistant_tick(context: OpExecutionContext) -> dict:
    """Run the AI for each gameweek due (2 hours before its first kickoff), score accas as results come in,
    and replace an acca that lost with a new one from the matches not started yet.
    Does nothing while [assistant] is switched off or there is no API key."""
    from datetime import UTC, datetime

    cfg = get_config()
    with db.connect() as conn:
        now = datetime.now(UTC)
        ran = _assistant.due(conn, cfg, now)
        settled = _assistant.settle(conn, now, cfg.settings.tracker.postponed_void_hours)
        replaced = _assistant.replace_lost(conn, cfg, now)
    if ran or replaced:
        context.log.info(f"AI acca runs: {ran}; replacements for lost accas: {replaced}")
    return {"runs": ran, "settled": settled, "replaced": replaced}


@job
def assistant_job():
    assistant_tick()


@schedule(job=assistant_job, cron_schedule="*/5 * * * *", execution_timezone="UTC",
          default_status=DefaultScheduleStatus.RUNNING)  # fmt: skip
def assistant_5m(context: ScheduleEvaluationContext):
    return RunRequest(run_key=f"assistant:{context.scheduled_execution_time:%Y%m%d%H%M}")


# ---------------------------------------------------------------- paper suggestions (P3.0)
from fairline.tracker import paper as _paper  # noqa: E402


@op
def paper_tick(context: OpExecutionContext) -> dict:
    """Save new Line Lab suggestions as paper picks, and score finished ones. Free: no odds credits."""
    from datetime import UTC, datetime

    cfg = get_config()
    with db.connect() as conn:
        now = datetime.now(UTC)
        saved = _paper.capture(conn, cfg, now)
        scored = _paper.score(conn, cfg, now)
    if saved:
        context.log.info(f"paper picks saved: {saved}")
    return {"saved": saved} | scored


@job
def paper_job():
    paper_tick()


@schedule(job=paper_job, cron_schedule="*/5 * * * *", execution_timezone="UTC",
          default_status=DefaultScheduleStatus.RUNNING)  # fmt: skip
def paper_5m(context: ScheduleEvaluationContext):
    return RunRequest(run_key=f"paper:{context.scheduled_execution_time:%Y%m%d%H%M}")


defs = Definitions(
    assets=[fdcuk_season, dixon_coles_walkforward],
    jobs=[
        fdcuk_job,
        odds_tick_job,
        walkforward_job,
        fdo_season_job,
        fdo_window_job,
        tracker_refresh_job,
        assistant_job,
        paper_job,
    ],
    schedules=[
        fdcuk_current_season_daily,
        odds_tick_schedule,
        walkforward_daily,
        fdo_season_daily,
        fdo_window_15m,
        assistant_5m,
        paper_5m,
    ],
    sensors=[tracker_after_fdcuk],
)
