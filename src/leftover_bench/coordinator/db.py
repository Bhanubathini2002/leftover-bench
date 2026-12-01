"""SQLite persistence with versioned migrations and an append-only ledger."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from leftover_bench.payouts.ledger import Balance, EntryType, LedgerEntry, fold_balance

MIGRATIONS: list[str] = [
    # v1 - initial schema
    """
    CREATE TABLE contributors (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        email TEXT,
        api_key_hash TEXT NOT NULL UNIQUE,
        api_key_prefix TEXT NOT NULL,
        created_at TEXT NOT NULL,
        last_seen_at TEXT,
        canary_passed INTEGER NOT NULL DEFAULT 0,
        canary_failed INTEGER NOT NULL DEFAULT 0,
        tokens_contributed INTEGER NOT NULL DEFAULT 0,
        suspended INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        contributor_id INTEGER NOT NULL REFERENCES contributors(id),
        provider TEXT NOT NULL,
        model TEXT NOT NULL,
        client_version TEXT,
        started_at TEXT NOT NULL,
        UNIQUE (contributor_id, provider, model)
    );
    CREATE TABLE leases (
        id TEXT PRIMARY KEY,
        contributor_id INTEGER NOT NULL REFERENCES contributors(id),
        run_id INTEGER NOT NULL REFERENCES runs(id),
        task_id TEXT NOT NULL,
        suite TEXT NOT NULL,
        is_canary INTEGER NOT NULL,
        prompt_sha256 TEXT NOT NULL,
        max_tokens INTEGER NOT NULL,
        idempotency_key TEXT,
        status TEXT NOT NULL DEFAULT 'open',
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        UNIQUE (contributor_id, idempotency_key)
    );
    CREATE INDEX idx_leases_contrib ON leases(contributor_id, created_at);
    CREATE TABLE submissions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        lease_id TEXT NOT NULL UNIQUE REFERENCES leases(id),
        contributor_id INTEGER NOT NULL REFERENCES contributors(id),
        run_id INTEGER NOT NULL REFERENCES runs(id),
        task_id TEXT NOT NULL,
        suite TEXT NOT NULL,
        is_canary INTEGER NOT NULL,
        provider TEXT NOT NULL,
        model TEXT NOT NULL,
        output_sha256 TEXT NOT NULL,
        output_preview TEXT,
        prompt_tokens INTEGER NOT NULL,
        completion_tokens INTEGER NOT NULL,
        credited_tokens INTEGER NOT NULL,
        latency_ms REAL,
        verified_cost_usd REAL NOT NULL,
        score REAL NOT NULL,
        passed INTEGER NOT NULL,
        reward_usd REAL NOT NULL,
        flags TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_sub_model ON submissions(provider, model, suite);
    CREATE INDEX idx_sub_task ON submissions(task_id, model);
    CREATE TABLE ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        contributor_id INTEGER NOT NULL REFERENCES contributors(id),
        entry_type TEXT NOT NULL CHECK (entry_type IN
            ('EARNED','CANARY_PENALTY','PAYOUT_REQUESTED','PAYOUT_SETTLED','PAYOUT_FAILED')),
        amount_usd REAL NOT NULL CHECK (amount_usd >= 0),
        reference TEXT NOT NULL DEFAULT '',
        memo TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    );
    CREATE TRIGGER ledger_no_update BEFORE UPDATE ON ledger
        BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
    CREATE TRIGGER ledger_no_delete BEFORE DELETE ON ledger
        BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
    CREATE TABLE payouts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        contributor_id INTEGER NOT NULL REFERENCES contributors(id),
        amount_usd REAL NOT NULL,
        method TEXT NOT NULL,
        destination TEXT,
        status TEXT NOT NULL,
        external_ref TEXT,
        message TEXT,
        created_at TEXT NOT NULL,
        settled_at TEXT
    );
    """,
]


def utcnow() -> datetime:
    return datetime.now(UTC)


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


class Store:
    """Thread-safe wrapper around one SQLite connection."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
        self.migrate()

    # ------------------------------------------------------------ infra
    def migrate(self) -> int:
        with self._lock:
            self.conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
            row = self.conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
            current = row["v"] or 0
            for version, sql in enumerate(MIGRATIONS, start=1):
                if version > current:
                    script = f"BEGIN;{sql}; INSERT INTO schema_version VALUES ({version}); COMMIT;"
                    self.conn.executescript(script)
            return len(MIGRATIONS)

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            else:
                self.conn.execute("COMMIT")

    def one(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        with self._lock:
            return self.conn.execute(sql, params).fetchone()

    def all(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, params).fetchall()

    def close(self) -> None:
        self.conn.close()

    # ------------------------------------------------------------ contributors
    def create_contributor(self, name: str, email: str | None, key_hash: str, key_prefix: str) -> int:
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO contributors (name, email, api_key_hash, api_key_prefix, created_at) VALUES (?,?,?,?,?)",
                (name, email, key_hash, key_prefix, iso(utcnow())),
            )
            return int(cur.lastrowid)

    def contributor_by_key_hash(self, key_hash: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM contributors WHERE api_key_hash = ?", (key_hash,))

    def contributor(self, cid: int) -> sqlite3.Row | None:
        return self.one("SELECT * FROM contributors WHERE id = ?", (cid,))

    def touch(self, cid: int) -> None:
        with self.tx() as c:
            c.execute("UPDATE contributors SET last_seen_at = ? WHERE id = ?", (iso(utcnow()), cid))

    def get_or_create_run(self, cid: int, provider: str, model: str, client_version: str | None) -> int:
        with self.tx() as c:
            row = c.execute(
                "SELECT id FROM runs WHERE contributor_id=? AND provider=? AND model=?", (cid, provider, model)
            ).fetchone()
            if row:
                return int(row["id"])
            cur = c.execute(
                "INSERT INTO runs (contributor_id, provider, model, client_version, started_at) VALUES (?,?,?,?,?)",
                (cid, provider, model, client_version, iso(utcnow())),
            )
            return int(cur.lastrowid)

    # ------------------------------------------------------------ leases
    def expire_leases(self) -> int:
        with self.tx() as c:
            cur = c.execute(
                "UPDATE leases SET status='expired' WHERE status='open' AND expires_at < ?", (iso(utcnow()),)
            )
            return cur.rowcount

    def lease_by_idempotency(self, cid: int, key: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM leases WHERE contributor_id=? AND idempotency_key=?", (cid, key))

    def lease(self, lease_id: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM leases WHERE id = ?", (lease_id,))

    def create_lease(self, **f: Any) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO leases (id, contributor_id, run_id, task_id, suite, is_canary, prompt_sha256,"
                " max_tokens, idempotency_key, status, created_at, expires_at)"
                " VALUES (:id,:contributor_id,:run_id,:task_id,:suite,:is_canary,:prompt_sha256,:max_tokens,"
                " :idempotency_key,'open',:created_at,:expires_at)",
                f,
            )

    def claims_since(self, cid: int, since: datetime) -> int:
        row = self.one("SELECT COUNT(*) AS n FROM leases WHERE contributor_id=? AND created_at >= ?", (cid, iso(since)))
        return int(row["n"]) if row else 0

    def done_task_ids(self, cid: int, model: str) -> set[str]:
        rows = self.all(
            "SELECT l.task_id FROM leases l JOIN runs r ON r.id = l.run_id"
            " WHERE l.contributor_id=? AND r.model=? AND l.status IN ('open','submitted')",
            (cid, model),
        )
        return {r["task_id"] for r in rows}

    def task_coverage(self, model: str) -> dict[str, int]:
        rows = self.all("SELECT task_id, COUNT(*) AS n FROM submissions WHERE model=? GROUP BY task_id", (model,))
        return {r["task_id"]: int(r["n"]) for r in rows}

    # ------------------------------------------------------------ submissions + ledger
    def record_submission(
        self,
        sub: dict[str, Any],
        ledger_entries: list[LedgerEntry],
        canary_outcome: bool | None,
        suspend_below: float | None = None,
    ) -> int:
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO submissions (lease_id, contributor_id, run_id, task_id, suite, is_canary, provider,"
                " model, output_sha256, output_preview, prompt_tokens, completion_tokens, credited_tokens,"
                " latency_ms, verified_cost_usd, score, passed, reward_usd, flags, created_at) VALUES"
                " (:lease_id,:contributor_id,:run_id,:task_id,:suite,:is_canary,:provider,:model,:output_sha256,"
                " :output_preview,:prompt_tokens,:completion_tokens,:credited_tokens,:latency_ms,"
                " :verified_cost_usd,:score,:passed,:reward_usd,:flags,:created_at)",
                {**sub, "created_at": iso(utcnow())},
            )
            c.execute("UPDATE leases SET status='submitted' WHERE id=?", (sub["lease_id"],))
            c.execute(
                "UPDATE contributors SET tokens_contributed = tokens_contributed + ? WHERE id=?",
                (sub["credited_tokens"], sub["contributor_id"]),
            )
            if canary_outcome is not None:
                col = "canary_passed" if canary_outcome else "canary_failed"
                c.execute(f"UPDATE contributors SET {col} = {col} + 1 WHERE id=?", (sub["contributor_id"],))
            for e in ledger_entries:
                self._insert_ledger(c, e)
            return int(cur.lastrowid)

    @staticmethod
    def _insert_ledger(c: sqlite3.Connection, e: LedgerEntry) -> None:
        c.execute(
            "INSERT INTO ledger (contributor_id, entry_type, amount_usd, reference, memo, created_at)"
            " VALUES (?,?,?,?,?,?)",
            (e.contributor_id, str(e.entry_type), e.amount_usd, e.reference, e.memo, iso(utcnow())),
        )

    def add_ledger(self, e: LedgerEntry) -> None:
        with self.tx() as c:
            self._insert_ledger(c, e)

    def set_suspended(self, cid: int, suspended: bool) -> None:
        with self.tx() as c:
            c.execute("UPDATE contributors SET suspended=? WHERE id=?", (int(suspended), cid))

    def submission_by_lease(self, lease_id: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM submissions WHERE lease_id=?", (lease_id,))

    def ledger_entries(self, cid: int) -> list[LedgerEntry]:
        rows = self.all("SELECT * FROM ledger WHERE contributor_id=? ORDER BY id", (cid,))
        return [
            LedgerEntry(
                r["contributor_id"],
                EntryType(r["entry_type"]),
                r["amount_usd"],
                r["reference"],
                r["memo"],
                r["id"],
                r["created_at"],
            )
            for r in rows
        ]

    def balance(self, cid: int) -> Balance:
        return fold_balance(self.ledger_entries(cid))

    def consensus(self, task_id: str, model: str) -> dict[str, Any]:
        rows = self.all(
            "SELECT passed, COUNT(DISTINCT contributor_id) AS n FROM submissions"
            " WHERE task_id=? AND model=? GROUP BY passed",
            (task_id, model),
        )
        counts = {bool(r["passed"]): int(r["n"]) for r in rows}
        total = sum(counts.values())
        majority = max(counts.values()) if counts else 0
        return {
            "workers": total,
            "agreement": round(majority / total, 4) if total else None,
            "consensus_passed": (counts.get(True, 0) > counts.get(False, 0)) if total else None,
            "confirmed": total >= 2 and majority / total >= 2 / 3,
        }

    # ------------------------------------------------------------ payouts
    def create_payout(self, cid: int, amount: float, method: str, destination: str | None) -> int:
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO payouts (contributor_id, amount_usd, method, destination, status, created_at)"
                " VALUES (?,?,?,?, 'requested', ?)",
                (cid, amount, method, destination, iso(utcnow())),
            )
            pid = int(cur.lastrowid)
            self._insert_ledger(c, LedgerEntry(cid, EntryType.PAYOUT_REQUESTED, amount, f"payout:{pid}", method))
            return pid

    def finish_payout(self, pid: int, cid: int, amount: float, status: str, external_ref: str, message: str) -> None:
        with self.tx() as c:
            settled_at = iso(utcnow()) if status == "settled" else None
            c.execute(
                "UPDATE payouts SET status=?, external_ref=?, message=?, settled_at=? WHERE id=?",
                (status, external_ref, message, settled_at, pid),
            )
            if status == "settled":
                entry = LedgerEntry(cid, EntryType.PAYOUT_SETTLED, amount, f"payout:{pid}", external_ref)
                self._insert_ledger(c, entry)
            elif status == "failed":
                self._insert_ledger(c, LedgerEntry(cid, EntryType.PAYOUT_FAILED, amount, f"payout:{pid}", message))

    def payouts(self, cid: int) -> list[sqlite3.Row]:
        return self.all("SELECT * FROM payouts WHERE contributor_id=? ORDER BY id DESC", (cid,))

    # ------------------------------------------------------------ analytics
    def leaderboard(self) -> list[dict[str, Any]]:
        rows = self.all(
            "SELECT provider, model, suite, COUNT(*) AS n, SUM(passed) AS passed, AVG(score) AS score,"
            " SUM(credited_tokens) AS tokens, AVG(latency_ms) AS latency, COUNT(DISTINCT contributor_id) AS workers"
            " FROM submissions WHERE is_canary = 0 GROUP BY provider, model, suite"
        )
        models: dict[tuple[str, str], dict[str, Any]] = {}
        for r in rows:
            key = (r["provider"], r["model"])
            m = models.setdefault(
                key,
                {
                    "provider": r["provider"],
                    "model": r["model"],
                    "tasks": 0,
                    "passed": 0,
                    "tokens": 0,
                    "workers": 0,
                    "suites": {},
                    "_lat": [],
                },
            )
            m["tasks"] += r["n"]
            m["passed"] += r["passed"] or 0
            m["tokens"] += r["tokens"] or 0
            m["workers"] = max(m["workers"], r["workers"])
            m["_lat"].append((r["latency"] or 0) * r["n"])
            m["suites"][r["suite"]] = {
                "tasks": r["n"],
                "pass_rate": round((r["passed"] or 0) / r["n"], 4),
                "mean_score": round(r["score"] or 0, 4),
            }
        out = []
        for m in models.values():
            lat = m.pop("_lat")
            m["pass_rate"] = round(m["passed"] / m["tasks"], 4) if m["tasks"] else 0.0
            m["avg_latency_ms"] = round(sum(lat) / m["tasks"], 1) if m["tasks"] else None
            m["score"] = round(sum(s["mean_score"] for s in m["suites"].values()) / len(m["suites"]), 4)
            out.append(m)
        out.sort(key=lambda m: (-m["score"], -m["tasks"]))
        for i, m in enumerate(out, start=1):
            m["rank"] = i
        return out

    def stats(self) -> dict[str, Any]:
        def scalar(sql: str, params: tuple[Any, ...] = ()) -> Any:
            row = self.one(sql, params)
            return row[0] if row and row[0] is not None else 0

        day_ago = iso(utcnow() - timedelta(hours=24))
        ledger = {
            r["entry_type"]: r["s"]
            for r in self.all("SELECT entry_type, SUM(amount_usd) AS s FROM ledger GROUP BY entry_type")
        }
        suites = [
            {"suite": r["suite"], "submissions": r["n"], "pass_rate": round((r["p"] or 0) / r["n"], 4)}
            for r in self.all(
                "SELECT suite, COUNT(*) AS n, SUM(passed) AS p FROM submissions"
                " WHERE is_canary=0 GROUP BY suite ORDER BY suite"
            )
        ]
        canary_n = scalar("SELECT COUNT(*) FROM submissions WHERE is_canary=1")
        canary_p = scalar("SELECT SUM(passed) FROM submissions WHERE is_canary=1")
        earned = ledger.get("EARNED", 0.0)
        penalties = ledger.get("CANARY_PENALTY", 0.0)
        requested = ledger.get("PAYOUT_REQUESTED", 0.0)
        settled = ledger.get("PAYOUT_SETTLED", 0.0)
        failed = ledger.get("PAYOUT_FAILED", 0.0)
        return {
            "contributors": scalar("SELECT COUNT(*) FROM contributors"),
            "active_contributors_24h": scalar(
                "SELECT COUNT(DISTINCT contributor_id) FROM submissions WHERE created_at >= ?", (day_ago,)
            ),
            "submissions": scalar("SELECT COUNT(*) FROM submissions"),
            "verified_tasks": scalar("SELECT COUNT(*) FROM submissions WHERE is_canary=0"),
            "tokens_contributed": scalar("SELECT SUM(credited_tokens) FROM submissions"),
            "models": scalar("SELECT COUNT(DISTINCT provider || '/' || model) FROM submissions"),
            "open_leases": scalar("SELECT COUNT(*) FROM leases WHERE status='open'"),
            "canary_pass_rate": round(canary_p / canary_n, 4) if canary_n else None,
            "suites": suites,
            "payout_pool": {
                "earned_usd": round(earned, 6),
                "penalties_usd": round(penalties, 6),
                "requested_usd": round(requested, 6),
                "settled_usd": round(settled, 6),
                "pending_usd": round(requested - settled - failed, 6),
                "outstanding_usd": round(max(0.0, earned - penalties - requested + failed), 6),
            },
        }
