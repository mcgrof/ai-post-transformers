"""Queue one reproducible MCP build per approved paper and converter policy."""

import json
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import time
import uuid

from .store import digest, encoded, source_identity

TERMINAL = {"published", "skipped", "blocked", "cancelled"}


class BuildQueue:
    def __init__(self, directory):
        self.directory = Path(directory).expanduser().absolute()
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.directory / "builds.db"
        with self.connect() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, data TEXT NOT NULL, state TEXT NOT NULL,
                    token TEXT, lease REAL NOT NULL DEFAULT 0, updated REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS pending_jobs ON jobs(state,lease);
                CREATE TABLE IF NOT EXISTS approvals (
                    approval_id TEXT NOT NULL, job_id TEXT NOT NULL,
                    data TEXT NOT NULL, PRIMARY KEY(approval_id,job_id));
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, job_id TEXT NOT NULL,
                    at REAL NOT NULL, state TEXT NOT NULL, details TEXT NOT NULL);
            """)

    @contextmanager
    def connect(self):
        c = sqlite3.connect(self.path, timeout=15)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        try:
            with c:
                yield c
        finally:
            c.close()

    def enqueue(
        self,
        source_url,
        approval,
        *,
        policy,
        paper_title="",
        fingerprint="",
        kv_sharing=None
    ):
        if approval.get("visibility") != "public":
            return None
        if not approval.get("approved") or not approval.get("id"):
            raise ValueError("A public podcast approval is required")
        key, _, version = source_identity(source_url)
        job_id = "mcp-" + digest(encoded([key, version, policy, fingerprint]))[:24]
        waiting = kv_sharing and kv_sharing["status"] == "pending"
        state = "waiting_knlp" if waiting else "queued"
        data = dict(
            id=job_id,
            paper_key=key,
            source_url=source_url,
            paper_title=paper_title,
            policy=policy,
            state=state,
            fingerprint=fingerprint,
            attempts=0,
            created_at=time.time(),
        )
        if kv_sharing and kv_sharing["status"] != "unrelated":
            data["kv_sharing"] = kv_sharing
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            inserted = c.execute(
                "INSERT OR IGNORE INTO jobs VALUES (?,?,?,NULL,0,?)",
                (job_id, encoded(data), state, time.time()),
            ).rowcount
            c.execute(
                "INSERT OR REPLACE INTO approvals VALUES (?,?,?)",
                (approval["id"], job_id, encoded(approval)),
            )
            previous = c.execute(
                "SELECT state,data FROM jobs WHERE id=?", (job_id,)
            ).fetchone()
            old = json.loads(previous["data"])
            # Keep the existing approval identity and history while waiting
            # for a pinned, independently evaluated implementation.
            changed = previous["state"] == "cancelled" or (
                previous["state"] in {"queued", "waiting_knlp"}
                and kv_sharing is not None
                and old.get("kv_sharing") != data.get("kv_sharing")
            )
            if changed:
                if kv_sharing is None and old.get("kv_sharing"):
                    data["kv_sharing"] = old["kv_sharing"]
                    if old["kv_sharing"]["status"] == "pending":
                        state = data["state"] = "waiting_knlp"
                data.update(created_at=old["created_at"], attempts=old["attempts"])
                c.execute(
                    "UPDATE jobs SET state=?,data=?,updated=? WHERE id=?",
                    (state, encoded(data), time.time(), job_id),
                )
            if inserted or changed:
                c.execute(
                    "INSERT INTO events(job_id,at,state,details) VALUES (?,?,?,?)",
                    (job_id, time.time(), state, encoded({"approval": approval["id"]})),
                )
        return job_id

    def jobs(self):
        with self.connect() as c:
            return [
                json.loads(row["data"])
                for row in c.execute("SELECT data FROM jobs ORDER BY updated,id")
            ]

    def get(self, job_id):
        with self.connect() as c:
            row = c.execute("SELECT data FROM jobs WHERE id=?", (job_id,)).fetchone()
            return json.loads(row[0]) if row else None

    def approvals(self, job_id):
        with self.connect() as c:
            return [
                json.loads(row[0])
                for row in c.execute(
                    "SELECT data FROM approvals WHERE job_id=?", (job_id,)
                )
            ]

    def claim(self, *, lease_seconds=14400):
        if lease_seconds <= 0:
            raise ValueError("A positive lease is required")
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            for expired in c.execute(
                "SELECT * FROM jobs WHERE state='building' AND lease<?", (time.time(),)
            ).fetchall():
                data = json.loads(expired["data"])
                if data["attempts"] >= 3:
                    data.update(
                        state="failed",
                        reason="Worker exited repeatedly; explicit retry required",
                    )
                    c.execute(
                        "UPDATE jobs SET state='failed',data=?,token=NULL,lease=0 WHERE id=?",
                        (encoded(data), expired["id"]),
                    )
            row = c.execute(
                "SELECT * FROM jobs WHERE state='queued' OR (state='building' AND lease<?) "
                "ORDER BY json_extract(data,'$.kv_sharing.status')='ready' DESC, updated,id LIMIT 1",
                (time.time(),),
            ).fetchone()
            if row is None:
                return None
            data = json.loads(row["data"])
            token = uuid.uuid4().hex
            data.update(
                state="building", claim_token=token, attempts=data["attempts"] + 1
            )
            c.execute(
                "UPDATE jobs SET state='building',data=?,token=?,lease=?,updated=? WHERE id=?",
                (
                    encoded(data),
                    token,
                    time.time() + lease_seconds,
                    time.time(),
                    row["id"],
                ),
            )
            c.execute(
                "INSERT INTO events(job_id,at,state,details) VALUES (?,?,?,?)",
                (
                    row["id"],
                    time.time(),
                    "building",
                    encoded({"attempt": data["attempts"]}),
                ),
            )
            return data

    def finish(self, job_id, token, state, **values):
        if state not in TERMINAL | {"package_ready", "failed"}:
            raise ValueError("Unsupported build state")
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if (
                row is None
                or row["token"] != token
                or row["state"] != "building"
                or row["lease"] < time.time()
            ):
                raise ValueError("Build lease no longer belongs to this worker")
            data = json.loads(row["data"])
            data.update(values, state=state, finished_at=time.time())
            data.pop("claim_token", None)
            c.execute(
                "UPDATE jobs SET state=?,data=?,token=NULL,lease=0,updated=? WHERE id=?",
                (state, encoded(data), time.time(), job_id),
            )
            c.execute(
                "INSERT INTO events(job_id,at,state,details) VALUES (?,?,?,?)",
                (job_id, time.time(), state, encoded(values)),
            )
            return data

    def update_ready(self, job_id, **values):
        """Record distribution only after the package has passed its gates."""
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute(
                "SELECT data,state FROM jobs WHERE id=?", (job_id,)
            ).fetchone()
            if row is None or row["state"] not in {"package_ready", "published"}:
                raise ValueError("Build is not ready for distribution")
            if values.get("state", row["state"]) not in {"package_ready", "published"}:
                raise ValueError("Invalid distribution state")
            data = dict(json.loads(row["data"]), **values)
            c.execute(
                "UPDATE jobs SET data=?,state=?,updated=? WHERE id=?",
                (encoded(data), data["state"], time.time(), job_id),
            )
            return data

    def retry(self, job_id):
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute(
                "SELECT data,state FROM jobs WHERE id=?", (job_id,)
            ).fetchone()
            if row is None or row["state"] not in {"failed", "blocked"}:
                raise ValueError("Only failed or blocked builds can be retried")
            data = dict(json.loads(row["data"]), state="queued")
            c.execute(
                "UPDATE jobs SET data=?,state='queued',token=NULL,lease=0,updated=? WHERE id=?",
                (encoded(data), time.time(), job_id),
            )
