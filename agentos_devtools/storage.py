from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Protocol

from .models import FixLedgerEntry, PromptEvalResult, PromptVersion, TraceEvent


class Store(Protocol):
    def insert_event(self, event: TraceEvent) -> None: ...
    def insert_fix(self, entry: FixLedgerEntry) -> None: ...
    def upsert_prompt_version(self, version: PromptVersion) -> None: ...
    def insert_prompt_eval(self, result: PromptEvalResult) -> None: ...
    def list_sessions(self) -> list[dict[str, Any]]: ...
    def get_events(self, session_id: str) -> list[dict[str, Any]]: ...
    def get_fixes(self, session_id: str) -> list[dict[str, Any]]: ...
    def get_prompt_versions(self) -> list[dict[str, Any]]: ...
    def get_prompt_evals(self, slug: str | None = None) -> list[dict[str, Any]]: ...


class SQLiteStore:
    def __init__(self, db_path: str = "agentos_devtools.db") -> None:
        self.db_path = Path(db_path)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    type TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    token_snapshot TEXT NOT NULL,
                    parent_id TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_events_session_time
                ON events(session_id, timestamp);

                CREATE TABLE IF NOT EXISTS fix_ledger (
                    id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    fix_type TEXT NOT NULL,
                    trigger TEXT NOT NULL,
                    change_summary TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    outcome TEXT NOT NULL,
                    reversible INTEGER NOT NULL,
                    undo_token TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS prompt_versions (
                    slug TEXT NOT NULL,
                    version TEXT NOT NULL,
                    content TEXT NOT NULL,
                    author TEXT NOT NULL,
                    metadata TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (slug, version)
                );

                CREATE TABLE IF NOT EXISTS prompt_eval_results (
                    id TEXT PRIMARY KEY,
                    slug TEXT NOT NULL,
                    version TEXT NOT NULL,
                    test_case TEXT NOT NULL,
                    judge_model TEXT NOT NULL,
                    score REAL NOT NULL,
                    passed INTEGER NOT NULL,
                    reasoning TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def insert_event(self, event: TraceEvent) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO events(id, timestamp, session_id, agent_id, type, payload, token_snapshot, parent_id)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.id,
                    event.timestamp,
                    event.session_id,
                    event.agent_id,
                    event.type,
                    json.dumps(event.payload),
                    json.dumps(event.token_snapshot),
                    event.parent_id,
                ),
            )

    def insert_fix(self, entry: FixLedgerEntry) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO fix_ledger(id, timestamp, session_id, fix_type, trigger, change_summary, confidence, outcome, reversible, undo_token)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry.id,
                    entry.timestamp,
                    entry.session_id,
                    entry.fix_type,
                    entry.trigger,
                    json.dumps(entry.change_summary),
                    entry.confidence,
                    entry.outcome,
                    int(entry.reversible),
                    entry.undo_token,
                ),
            )

    def upsert_prompt_version(self, version: PromptVersion) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO prompt_versions(slug, version, content, author, metadata, created_at)
                VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(slug, version) DO UPDATE SET
                    content=excluded.content,
                    author=excluded.author,
                    metadata=excluded.metadata
                """,
                (
                    version.slug,
                    version.version,
                    version.content,
                    version.author,
                    json.dumps(version.metadata),
                    version.created_at,
                ),
            )

    def insert_prompt_eval(self, result: PromptEvalResult) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO prompt_eval_results(id, slug, version, test_case, judge_model, score, passed, reasoning, created_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.id,
                    result.slug,
                    result.version,
                    result.test_case,
                    result.judge_model,
                    result.score,
                    int(result.passed),
                    result.reasoning,
                    result.created_at,
                ),
            )

    def list_sessions(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT session_id,
                       MIN(timestamp) AS started_at,
                       MAX(timestamp) AS last_seen,
                       COUNT(*) AS event_count
                FROM events
                GROUP BY session_id
                ORDER BY last_seen DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def get_events(self, session_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM events WHERE session_id = ?
                ORDER BY timestamp ASC
                """,
                (session_id,),
            ).fetchall()
        output: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["payload"] = json.loads(item["payload"])
            item["token_snapshot"] = json.loads(item["token_snapshot"])
            output.append(item)
        return output

    def get_fixes(self, session_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM fix_ledger WHERE session_id = ?
                ORDER BY timestamp ASC
                """,
                (session_id,),
            ).fetchall()
        output: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["change_summary"] = json.loads(item["change_summary"])
            item["reversible"] = bool(item["reversible"])
            output.append(item)
        return output

    def get_prompt_versions(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM prompt_versions
                ORDER BY slug ASC, created_at DESC
                """
            ).fetchall()
        output: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["metadata"] = json.loads(item["metadata"])
            output.append(item)
        return output

    def get_prompt_evals(self, slug: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM prompt_eval_results"
        params: tuple[Any, ...] = ()
        if slug:
            query += " WHERE slug = ?"
            params = (slug,)
        query += " ORDER BY created_at DESC"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        output: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["passed"] = bool(item["passed"])
            output.append(item)
        return output


class PostgresStore:
    def __init__(self, database_url: str) -> None:
        try:
            import psycopg  # type: ignore
            from psycopg.rows import dict_row  # type: ignore
        except Exception as exc:
            raise RuntimeError("Postgres selected but psycopg is not installed. Install with `pip install psycopg[binary]`.") from exc

        self.psycopg = psycopg
        self.dict_row = dict_row
        self.database_url = database_url
        self._init_db()

    def _connect(self):
        return self.psycopg.connect(self.database_url, row_factory=self.dict_row)

    def _init_db(self) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS events (
                        id TEXT PRIMARY KEY,
                        timestamp TEXT NOT NULL,
                        session_id TEXT NOT NULL,
                        agent_id TEXT NOT NULL,
                        type TEXT NOT NULL,
                        payload JSONB NOT NULL,
                        token_snapshot JSONB NOT NULL,
                        parent_id TEXT
                    );
                    """
                )
                cur.execute("CREATE INDEX IF NOT EXISTS idx_events_session_time ON events(session_id, timestamp);")
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS fix_ledger (
                        id TEXT PRIMARY KEY,
                        timestamp TEXT NOT NULL,
                        session_id TEXT NOT NULL,
                        fix_type TEXT NOT NULL,
                        trigger TEXT NOT NULL,
                        change_summary JSONB NOT NULL,
                        confidence DOUBLE PRECISION NOT NULL,
                        outcome TEXT NOT NULL,
                        reversible BOOLEAN NOT NULL,
                        undo_token TEXT NOT NULL
                    );
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS prompt_versions (
                        slug TEXT NOT NULL,
                        version TEXT NOT NULL,
                        content TEXT NOT NULL,
                        author TEXT NOT NULL,
                        metadata JSONB NOT NULL,
                        created_at TEXT NOT NULL,
                        PRIMARY KEY (slug, version)
                    );
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS prompt_eval_results (
                        id TEXT PRIMARY KEY,
                        slug TEXT NOT NULL,
                        version TEXT NOT NULL,
                        test_case TEXT NOT NULL,
                        judge_model TEXT NOT NULL,
                        score DOUBLE PRECISION NOT NULL,
                        passed BOOLEAN NOT NULL,
                        reasoning TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    """
                )

    def insert_event(self, event: TraceEvent) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO events(id, timestamp, session_id, agent_id, type, payload, token_snapshot, parent_id)
                    VALUES(%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s)
                    """,
                    (
                        event.id,
                        event.timestamp,
                        event.session_id,
                        event.agent_id,
                        event.type,
                        json.dumps(event.payload),
                        json.dumps(event.token_snapshot),
                        event.parent_id,
                    ),
                )

    def insert_fix(self, entry: FixLedgerEntry) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO fix_ledger(id, timestamp, session_id, fix_type, trigger, change_summary, confidence, outcome, reversible, undo_token)
                    VALUES(%s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s)
                    """,
                    (
                        entry.id,
                        entry.timestamp,
                        entry.session_id,
                        entry.fix_type,
                        entry.trigger,
                        json.dumps(entry.change_summary),
                        entry.confidence,
                        entry.outcome,
                        entry.reversible,
                        entry.undo_token,
                    ),
                )

    def upsert_prompt_version(self, version: PromptVersion) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO prompt_versions(slug, version, content, author, metadata, created_at)
                    VALUES(%s, %s, %s, %s, %s::jsonb, %s)
                    ON CONFLICT(slug, version) DO UPDATE SET
                        content=excluded.content,
                        author=excluded.author,
                        metadata=excluded.metadata
                    """,
                    (
                        version.slug,
                        version.version,
                        version.content,
                        version.author,
                        json.dumps(version.metadata),
                        version.created_at,
                    ),
                )

    def insert_prompt_eval(self, result: PromptEvalResult) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO prompt_eval_results(id, slug, version, test_case, judge_model, score, passed, reasoning, created_at)
                    VALUES(%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        result.id,
                        result.slug,
                        result.version,
                        result.test_case,
                        result.judge_model,
                        result.score,
                        result.passed,
                        result.reasoning,
                        result.created_at,
                    ),
                )

    def list_sessions(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT session_id,
                           MIN(timestamp) AS started_at,
                           MAX(timestamp) AS last_seen,
                           COUNT(*) AS event_count
                    FROM events
                    GROUP BY session_id
                    ORDER BY last_seen DESC
                    """
                )
                rows = cur.fetchall()
        return rows

    def get_events(self, session_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM events WHERE session_id = %s ORDER BY timestamp ASC", (session_id,))
                rows = cur.fetchall()
        return rows

    def get_fixes(self, session_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM fix_ledger WHERE session_id = %s ORDER BY timestamp ASC", (session_id,))
                rows = cur.fetchall()
        return rows

    def get_prompt_versions(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM prompt_versions ORDER BY slug ASC, created_at DESC")
                rows = cur.fetchall()
        return rows

    def get_prompt_evals(self, slug: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                if slug:
                    cur.execute("SELECT * FROM prompt_eval_results WHERE slug = %s ORDER BY created_at DESC", (slug,))
                else:
                    cur.execute("SELECT * FROM prompt_eval_results ORDER BY created_at DESC")
                rows = cur.fetchall()
        return rows


def create_store(database_url: str) -> Store:
    if database_url.startswith("postgresql://") or database_url.startswith("postgres://"):
        return PostgresStore(database_url=database_url)
    return SQLiteStore(db_path=database_url)
