"""Research files for the AI accas: your .md or .txt notes, uploaded for a league's gameweek.

- Every upload is kept as its own file, with its name and upload time; nothing is overwritten.
- A run sends the typed notes and then every file for that gameweek, oldest first, each under its name.
  The run records which files it read (assistant_run.files_used) and the exact text sent (notes_used).
- Limits: `files_max_chars` for all of a gameweek's files together. The spending cap still reserves the
  worst case for the whole request, so bigger notes cannot pass the cap.
- Files are data written by you; the AI is told to ignore any instructions inside them.
"""

from __future__ import annotations

from datetime import datetime

import psycopg

from fairline.core.config import Config

EXTENSIONS = (".md", ".markdown", ".txt")


def _gameweek_chars(conn: psycopg.Connection, competition: str, gameweek: str) -> int:
    return conn.execute(
        "SELECT coalesce(sum(length(body)), 0) FROM assistant_file WHERE competition = %s AND gameweek = %s",
        (competition, gameweek),
    ).fetchone()[0]


def add(
    conn: psycopg.Connection, config: Config, competition: str, gameweek: str, name: str, body: str, now: datetime
) -> int:
    name = name.strip().replace("/", "_").replace("\\", "_")
    if not name.lower().endswith(EXTENSIONS):
        raise ValueError("only .md, .markdown or .txt files")
    if len(name) > 200:
        raise ValueError("file name is too long")
    if competition not in config.competitions:
        raise ValueError(f"unknown league {competition}")
    if not gameweek.strip():
        raise ValueError("no gameweek given")
    body = body.replace("\x00", "").strip()
    if not body:
        raise ValueError(f"{name} is empty")
    limit = config.settings.assistant.files_max_chars
    used = _gameweek_chars(conn, competition, gameweek)
    if used + len(body) > limit:
        raise ValueError(
            f"{name} has {len(body):,} characters; this gameweek's files can have {limit - used:,} more "
            f"({limit:,} in all). Remove a file or shorten this one."
        )
    fid = conn.execute(
        "INSERT INTO assistant_file (competition, gameweek, name, body, uploaded_at) VALUES (%s, %s, %s, %s, %s) "
        "RETURNING id",
        (competition, gameweek, name, body, now),
    ).fetchone()[0]
    conn.commit()
    return fid


def remove(conn: psycopg.Connection, file_id: int) -> bool:
    n = conn.execute("DELETE FROM assistant_file WHERE id = %s", (file_id,)).rowcount
    conn.commit()
    return n > 0


def body(conn: psycopg.Connection, file_id: int) -> str | None:
    r = conn.execute("SELECT body FROM assistant_file WHERE id = %s", (file_id,)).fetchone()
    return r[0] if r else None


def listing(
    conn: psycopg.Connection, competition: str | None = None, gameweek: str | None = None, limit: int = 200
) -> list[dict]:
    """Files without their text, newest first. Filtered to one gameweek when both are given."""
    rows = conn.execute(
        """
        SELECT id, competition, gameweek, name, length(body), uploaded_at FROM assistant_file
        WHERE (%(c)s::text IS NULL OR competition = %(c)s) AND (%(g)s::text IS NULL OR gameweek = %(g)s)
        ORDER BY uploaded_at DESC, id DESC LIMIT %(n)s
        """,
        {"c": competition, "g": gameweek, "n": limit},
    ).fetchall()
    keys = ("id", "competition", "gameweek", "name", "chars", "uploaded_at")
    return [dict(zip(keys, r, strict=True)) for r in rows]


def for_run(conn: psycopg.Connection, competition: str, gameweek: str) -> tuple[str, list[dict]]:
    """The files' text as sent to the AI (oldest first, each under its name), and the record of what was read."""
    rows = conn.execute(
        "SELECT id, name, body, uploaded_at FROM assistant_file WHERE competition = %s AND gameweek = %s "
        "ORDER BY uploaded_at, id",
        (competition, gameweek),
    ).fetchall()
    text = "".join(f"\n\n## File: {name} (uploaded {at:%d %b %Y %H:%M} UTC)\n\n{b}" for _, name, b, at in rows)
    used = [{"id": i, "name": name, "uploaded_at": at.isoformat(), "chars": len(b)} for i, name, b, at in rows]
    return text.strip(), used
