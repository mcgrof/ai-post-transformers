"""Retain source versions and search separately authorized text indexes."""

import hashlib
import json
import os
import re
import sqlite3
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from . import SCHEMA_VERSION

PARSER_VERSION = "aipt-text-1"
MAX_CHUNK_CHARS = 1600
CHUNK_OVERLAP_CHARS = 200
MAX_READ_CHARS = 16000
RESULT_TTL_SECONDS = 86400
STOP_WORDS = set(
    "a an and are as at be by did do does for from had has have how "
    "i in is it me of on or our papers podcast say that the their "
    "these this to was we were what when where which with you".split()
)


class CorpusError(ValueError):
    """An explicit corpus or request state suitable for a client response."""

    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def encoded(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True)


def digest(value):
    if isinstance(value, str):
        value = value.encode("utf-8", errors="replace")
    return hashlib.sha256(value).hexdigest()


def release_summary(release):
    """Keep discovery bounded; obtain tool schemas from the selected endpoint."""
    fields = (
        "paper_key",
        "release_id",
        "title",
        "status",
        "capability",
        "endpoint",
        "transport",
        "auth",
        "source_url",
        "package_url",
        "package_sha256",
        "converter",
        "converter_commit",
        "code_repository",
        "code_commit",
        "limitations",
        "last_successful_check",
        "catalog_url",
        "docs_url",
    )
    return dict(
        {key: release[key] for key in fields if key in release},
        source_version_count=len(release.get("source_versions", [])),
        tool_names=[tool["name"] for tool in release.get("tools", [])],
    )


def source_identity(value):
    """Identify a work without merging titles or discarding source versions."""
    value = value.strip()
    arxiv = re.fullmatch(r"(?:arxiv:|arxiv-)?(\d{4}\.\d{4,5})(v\d+)?", value)
    if not arxiv:
        parsed = urlsplit(value)
        if parsed.hostname in {
            "arxiv.org",
            "www.arxiv.org",
            "export.arxiv.org",
        }:
            arxiv = re.fullmatch(
                r"/(?:abs|pdf|html)/(\d{4}\.\d{4,5})(v\d+)?(?:\.pdf)?/?",
                parsed.path,
            )
    if arxiv:
        base, version = arxiv.group(1), arxiv.group(2) or ""
        return (
            f"arxiv-{base}",
            f"https://arxiv.org/abs/{base}{version}",
            version or "unversioned",
        )
    if (
        value.lower().startswith("doi:")
        or "doi.org/" in value
        or re.fullmatch(r"10\.\d{4,9}/\S+", value)
    ):
        doi = (
            re.sub(r"^doi:", "", value, flags=re.I)
            .split("doi.org/")[-1]
            .lower()
        )
        return (
            "doi-" + digest(doi)[:24],
            "https://doi.org/" + doi,
            "unversioned",
        )
    parts = urlsplit(value)
    if parts.scheme in ("http", "https") and parts.netloc:
        canonical = urlunsplit(
            (
                parts.scheme.lower(),
                parts.netloc.lower(),
                parts.path,
                parts.query,
                "",
            )
        )
        return "url-" + digest(canonical)[:24], canonical, "unversioned"
    return "input-" + digest(value)[:24], value, "unversioned"


def acl(alias, owner):
    if owner:
        return (
            f"({alias}.visibility='public' OR ({alias}.visibility='owner' AND {alias}.owner=?))",
            [owner],
        )
    return f"{alias}.visibility='public'", []


def fts_name(owner=None):
    return "fts_owner_" + digest(owner)[:24] if owner else "fts_public"


def chunk_rows(document_id, sections):
    ordinal = 0
    for section in sections:
        text = section["text"]
        for start in range(
            0, len(text), MAX_CHUNK_CHARS - CHUNK_OVERLAP_CHARS
        ):
            part = text[start : start + MAX_CHUNK_CHARS]
            if not part.strip():
                continue
            locator = dict(
                section.get("locator", {}),
                section=str(ordinal),
                char_start=start,
                char_end=start + len(part),
            )
            yield document_id + f"-c{ordinal}", ordinal, part, locator
            ordinal += 1


class Corpus:
    def __init__(self, directory):
        self.directory = Path(directory).expanduser().resolve()
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db_path = self.directory / "corpus.db"
        self.objects = self.directory / "objects"
        self.objects.mkdir(exist_ok=True, mode=0o700)
        with self.connection() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                INSERT OR IGNORE INTO meta VALUES ('schema_version','1');
                INSERT OR IGNORE INTO meta VALUES ('revision','0');
                CREATE TABLE IF NOT EXISTS papers (
                    key TEXT PRIMARY KEY, title TEXT NOT NULL, metadata TEXT NOT NULL,
                    visibility TEXT NOT NULL, owner TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS aliases (
                    alias TEXT PRIMARY KEY, paper_key TEXT NOT NULL,
                    visibility TEXT NOT NULL, owner TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS episodes (
                    key TEXT PRIMARY KEY, title TEXT NOT NULL, url TEXT NOT NULL,
                    date TEXT NOT NULL, metadata TEXT NOT NULL,
                    visibility TEXT NOT NULL, owner TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS episode_papers (
                    episode_key TEXT NOT NULL, paper_key TEXT NOT NULL,
                    PRIMARY KEY (episode_key,paper_key));
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY, logical_key TEXT NOT NULL, kind TEXT NOT NULL,
                    title TEXT NOT NULL, source_url TEXT NOT NULL, version TEXT NOT NULL,
                    sha256 TEXT NOT NULL, parser_version TEXT NOT NULL,
                    fetched_at TEXT NOT NULL, outcome TEXT NOT NULL, error TEXT,
                    visibility TEXT NOT NULL, owner TEXT NOT NULL, rights TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1, retired INTEGER NOT NULL DEFAULT 0,
                    manifest TEXT NOT NULL, metadata TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS documents_logical ON documents(logical_key);
                CREATE TABLE IF NOT EXISTS document_papers (
                    document_id TEXT NOT NULL, paper_key TEXT NOT NULL,
                    PRIMARY KEY (document_id,paper_key));
                CREATE TABLE IF NOT EXISTS document_episodes (
                    document_id TEXT NOT NULL, episode_key TEXT NOT NULL,
                    PRIMARY KEY (document_id,episode_key));
                CREATE TABLE IF NOT EXISTS chunks (
                    rowid INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL,
                    document_id TEXT NOT NULL, ordinal INTEGER NOT NULL,
                    text TEXT NOT NULL, locator TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS chunks_document ON chunks(document_id);
                CREATE TABLE IF NOT EXISTS result_sets (
                    id TEXT PRIMARY KEY, principal TEXT NOT NULL, revision INTEGER NOT NULL,
                    expires REAL NOT NULL, query TEXT NOT NULL, hits TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sync_tasks (
                    key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, status TEXT NOT NULL,
                    error TEXT, updated REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS releases (
                    id TEXT PRIMARY KEY, paper_key TEXT NOT NULL, status TEXT NOT NULL,
                    capability TEXT NOT NULL, manifest TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS document_papers_by_paper ON document_papers(paper_key,document_id);
                CREATE INDEX IF NOT EXISTS document_episodes_by_episode ON document_episodes(episode_key,document_id);
                CREATE INDEX IF NOT EXISTS episode_papers_by_paper ON episode_papers(paper_key,episode_key);
                CREATE INDEX IF NOT EXISTS documents_scope ON documents(visibility,owner,active,retired,kind);
                CREATE INDEX IF NOT EXISTS releases_by_paper ON releases(paper_key);
            """)
            self._ensure_fts(c, None)
            version = int(
                c.execute(
                    "SELECT value FROM meta WHERE key='schema_version'"
                ).fetchone()[0]
            )
            if version != SCHEMA_VERSION:
                raise CorpusError(
                    "schema_mismatch",
                    "Upgrade the corpus before using this client",
                )

    @contextmanager
    def connection(self):
        c = sqlite3.connect(self.db_path, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        try:
            with c:
                yield c
        finally:
            c.close()

    def _ensure_fts(self, c, owner):
        table = fts_name(owner)
        c.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS {table} USING fts5(text,title,chunk_id UNINDEXED)"
        )
        return table

    def _bump(self, c, visibility="public", owner=""):
        key = (
            "revision_public"
            if visibility == "public"
            else "revision_" + digest(owner)
        )
        c.execute("INSERT OR IGNORE INTO meta VALUES (?, '0')", (key,))
        c.execute(
            "UPDATE meta SET value=CAST(value AS INTEGER)+1 WHERE key=?",
            (key,),
        )

    def revision(self, c=None, owner=None):
        if c is not None:
            keys = ["revision_public"]
            if owner:
                keys.append("revision_" + digest(owner))
            return sum(
                int(r[0])
                for key in keys
                for r in c.execute(
                    "SELECT value FROM meta WHERE key=?", (key,)
                )
            )
        with self.connection() as c:
            return self.revision(c, owner)

    def retain_blob(self, content, suffix=".bin"):
        sha = digest(content)
        destination = self.objects / (sha + suffix)
        if not destination.exists():
            with tempfile.NamedTemporaryFile(
                dir=self.objects, delete=False
            ) as f:
                staging = Path(f.name)
                f.write(content)
            try:
                staging.replace(destination)
            finally:
                staging.unlink(missing_ok=True)
        return sha, destination.name

    def upsert_paper(
        self,
        identity,
        title="",
        *,
        metadata=None,
        visibility="unknown",
        owner="",
        aliases=(),
    ):
        key, url, version = source_identity(identity)
        title = title.strip() or (
            "arXiv " + key[6:] if key.startswith("arxiv-") else url
        )
        with self.connection() as c:
            old = c.execute(
                "SELECT * FROM papers WHERE key=?", (key,)
            ).fetchone()
            # Private acquisitions cannot overwrite an existing public description.
            if (
                old
                and old["visibility"] == "public"
                and visibility != "public"
            ):
                return key
            data = dict(metadata or {}, source_url=url)
            if old:
                data = dict(json.loads(old["metadata"]), **data)
                if title == url or title == "arXiv " + key[6:]:
                    title = old["title"]
            values = (title, encoded(data), visibility, owner)
            changed = not old or values != tuple(
                old[k] for k in ("title", "metadata", "visibility", "owner")
            )
            if changed:
                c.execute(
                    "INSERT OR REPLACE INTO papers VALUES (?,?,?,?,?)",
                    (key, *values),
                )
            for alias in {identity, key, url, *aliases}:
                existing = c.execute(
                    "SELECT paper_key FROM aliases WHERE alias=?", (alias,)
                ).fetchone()
                if existing and existing[0] != key:
                    raise CorpusError(
                        "alias_conflict",
                        "Alias already identifies a different paper",
                    )
                c.execute(
                    "INSERT OR IGNORE INTO aliases VALUES (?,?,?,?)",
                    (alias, key, visibility, owner),
                )
                c.execute(
                    "UPDATE aliases SET visibility=?,owner=? WHERE alias=?",
                    (visibility, owner, alias),
                )
            if changed:
                self._bump(c, visibility, owner)
        return key

    def upsert_episode(
        self,
        key,
        title,
        url,
        date,
        papers=(),
        *,
        metadata=None,
        visibility="unknown",
        owner="",
    ):
        values = (
            key,
            title,
            url,
            date,
            encoded(metadata or {}),
            visibility,
            owner,
        )
        with self.connection() as c:
            old = c.execute(
                "SELECT * FROM episodes WHERE key=?", (key,)
            ).fetchone()
            if not old or tuple(old) != values:
                c.execute(
                    "INSERT OR REPLACE INTO episodes VALUES (?,?,?,?,?,?,?)",
                    values,
                )
                self._bump(c, visibility, owner)
            for paper in papers:
                c.execute(
                    "INSERT OR IGNORE INTO episode_papers VALUES (?,?)",
                    (key, paper),
                )

    def put_document(
        self,
        logical_key,
        kind,
        title,
        source_url,
        sections,
        *,
        papers=(),
        episodes=(),
        version="unversioned",
        fetched_at=None,
        visibility="unknown",
        owner="",
        rights="unknown",
        metadata=None,
        outcome="ok",
        error=None,
    ):
        """Commit one content version and its authorized index atomically."""
        sections = [
            {
                "text": s["text"].encode("utf-8", errors="replace").decode(),
                "locator": s.get("locator", {}),
            }
            for s in sections
        ]
        content_hash = digest(encoded(sections))
        document_id = (
            "doc-"
            + digest(
                encoded(
                    [
                        logical_key,
                        content_hash,
                        version,
                        PARSER_VERSION,
                        (metadata or {}).get("original_sha256"),
                    ]
                )
            )[:32]
        )
        manifest = dict(
            id=document_id,
            logical_key=logical_key,
            kind=kind,
            title=title,
            source_url=source_url,
            version=version,
            sha256=content_hash,
            parser_version=PARSER_VERSION,
            sections=sections,
            fetched_at=fetched_at
            or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            outcome=outcome,
            error=error,
            visibility=visibility,
            owner=owner,
            rights=rights,
            papers=list(papers),
            episodes=list(episodes),
            metadata=metadata or {},
        )
        with self.connection() as c:
            old = c.execute(
                "SELECT * FROM documents WHERE id=?", (document_id,)
            ).fetchone()
            if (
                old
                and old["active"]
                and not old["retired"]
                and all(
                    old[k] == manifest[k]
                    for k in (
                        "visibility",
                        "owner",
                        "rights",
                        "outcome",
                        "error",
                    )
                )
            ):
                return document_id
            _, manifest_file = self.retain_blob(
                encoded(manifest).encode(), ".json"
            )
            previous = c.execute(
                "SELECT * FROM documents WHERE logical_key=?", (logical_key,)
            ).fetchall()
            for row in previous:
                if row["id"] == document_id:
                    table = self._ensure_fts(
                        c,
                        row["owner"] if row["visibility"] == "owner" else None,
                    )
                    c.execute(
                        f"DELETE FROM {table} WHERE chunk_id IN (SELECT id FROM chunks WHERE document_id=?)",
                        (row["id"],),
                    )
            c.execute(
                "UPDATE documents SET active=0 WHERE logical_key=? AND visibility=? AND owner=?",
                (logical_key, visibility, owner),
            )
            values = [
                manifest[k]
                for k in (
                    "id",
                    "logical_key",
                    "kind",
                    "title",
                    "source_url",
                    "version",
                    "sha256",
                    "parser_version",
                    "fetched_at",
                    "outcome",
                    "error",
                    "visibility",
                    "owner",
                    "rights",
                )
            ]
            c.execute(
                """INSERT OR REPLACE INTO documents VALUES
                      (?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,0,?,?)""",
                (*values, manifest_file, encoded(metadata or {})),
            )
            c.execute("DELETE FROM chunks WHERE document_id=?", (document_id,))
            for paper in papers:
                c.execute(
                    "INSERT OR IGNORE INTO document_papers VALUES (?,?)",
                    (document_id, paper),
                )
            for episode in episodes:
                c.execute(
                    "INSERT OR IGNORE INTO document_episodes VALUES (?,?)",
                    (document_id, episode),
                )
            table = self._ensure_fts(
                c, owner if visibility == "owner" else None
            )
            for chunk_id, ordinal, part, locator in chunk_rows(
                document_id, sections
            ):
                c.execute(
                    "INSERT INTO chunks(id,document_id,ordinal,text,locator) VALUES (?,?,?,?,?)",
                    (chunk_id, document_id, ordinal, part, encoded(locator)),
                )
                if visibility == "public" or (visibility == "owner" and owner):
                    c.execute(
                        f"INSERT INTO {table} VALUES (?,?,?)",
                        (part, title, chunk_id),
                    )
            old_scopes = {
                (r["visibility"], r["owner"])
                for r in previous
                if r["id"] == document_id
            }
            for scope, principal in old_scopes | {(visibility, owner)}:
                self._bump(c, scope, principal)
        return document_id

    def rebuild_index(self):
        """Rebuild chunks and FTS from retained manifests without widening access."""
        with self.connection() as c:
            c.execute("BEGIN IMMEDIATE")
            tables = [
                r[0]
                for r in c.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
                if re.fullmatch(r"fts_(public|owner_[0-9a-f]{24})", r[0])
            ]
            for table in tables:
                c.execute(f"DROP TABLE {table}")
            c.execute("DELETE FROM chunks")
            documents = c.execute(
                "SELECT * FROM documents WHERE retired=0"
            ).fetchall()
            count = 0
            for row in documents:
                path = self.objects / row["manifest"]
                if (
                    not path.is_file()
                    or digest(path.read_bytes()) + ".json" != path.name
                ):
                    raise CorpusError(
                        "artifact_unavailable",
                        "A retained manifest is missing or corrupt",
                    )
                manifest = json.loads(path.read_text())
                if digest(encoded(manifest["sections"])) != row["sha256"]:
                    raise CorpusError(
                        "artifact_unavailable",
                        "Retained passage hash differs from the catalog",
                    )
                table = self._ensure_fts(
                    c, row["owner"] if row["visibility"] == "owner" else None
                )
                for chunk_id, ordinal, text, locator in chunk_rows(
                    row["id"], manifest["sections"]
                ):
                    c.execute(
                        "INSERT INTO chunks(id,document_id,ordinal,text,locator) VALUES (?,?,?,?,?)",
                        (chunk_id, row["id"], ordinal, text, encoded(locator)),
                    )
                    if row["visibility"] == "public" or (
                        row["visibility"] == "owner" and row["owner"]
                    ):
                        c.execute(
                            f"INSERT INTO {table} VALUES (?,?,?)",
                            (text, row["title"], chunk_id),
                        )
                    count += 1
            self._ensure_fts(c, None)
        return {
            "documents": len(documents),
            "chunks": count,
            "corpus_revision": self.revision(),
        }

    def retire(self, logical_key):
        with self.connection() as c:
            rows = c.execute(
                "SELECT * FROM documents WHERE logical_key=? AND retired=0",
                (logical_key,),
            ).fetchall()
            for row in rows:
                table = self._ensure_fts(
                    c, row["owner"] if row["visibility"] == "owner" else None
                )
                c.execute(
                    f"DELETE FROM {table} WHERE chunk_id IN (SELECT id FROM chunks WHERE document_id=?)",
                    (row["id"],),
                )
            c.execute(
                "UPDATE documents SET active=0,retired=1 WHERE logical_key=?",
                (logical_key,),
            )
            for scope, principal in {
                (r["visibility"], r["owner"]) for r in rows
            }:
                self._bump(c, scope, principal)

    def _hit(self, c, chunk_id, owner, score=None, excerpt=None, paper=None):
        condition, args = acl("d", owner)
        row = c.execute(
            f"""SELECT ch.*,d.kind,d.title,d.source_url,d.version,d.sha256,
                           d.parser_version,d.fetched_at,d.active,d.metadata
                           FROM chunks ch JOIN documents d ON d.id=ch.document_id
                           WHERE ch.id=? AND d.retired=0 AND {condition}""",
            [chunk_id, *args],
        ).fetchone()
        if row is None:
            return None
        p_condition, p_args = acl("p", owner)
        papers = [
            r[0]
            for r in c.execute(
                f"SELECT dp.paper_key FROM document_papers dp JOIN papers p ON p.key=dp.paper_key WHERE dp.document_id=? AND {p_condition}",
                [row["document_id"], *p_args],
            )
        ]
        if paper and paper not in papers:
            return None
        ep_condition, ep_args = acl("e", owner)
        episodes = [
            dict(r)
            for r in c.execute(
                f"""SELECT e.key,e.title,e.url,e.date FROM episodes e
                    JOIN document_episodes de ON de.episode_key=e.key
                    WHERE de.document_id=? AND {ep_condition}""",
                [row["document_id"], *ep_args],
            )
        ]
        return dict(
            paper_keys=papers,
            document_id=row["document_id"],
            chunk_id=row["id"],
            kind=row["kind"],
            title=row["title"],
            source_url=row["source_url"],
            version=row["version"],
            sha256=row["sha256"],
            parser_version=row["parser_version"],
            fetched_at=row["fetched_at"],
            locator=json.loads(row["locator"]),
            excerpt=excerpt if excerpt is not None else row["text"][:480],
            score=score,
            episodes=episodes,
            historical=not bool(row["active"]),
            original_sha256=json.loads(row["metadata"]).get("original_sha256"),
        )

    def coverage(self, owner=None):
        condition, args = acl("d", owner)
        with self.connection() as c:
            counts = {
                r[0]: r[1]
                for r in c.execute(
                    f"SELECT d.kind,COUNT(*) FROM documents d WHERE d.active=1 AND d.retired=0 AND {condition} GROUP BY d.kind",
                    args,
                )
            }
            p_condition, p_args = acl("p", owner)
            papers = c.execute(
                f"SELECT COUNT(*) FROM papers p WHERE {p_condition}", p_args
            ).fetchone()[0]
            full = c.execute(
                f"""SELECT COUNT(DISTINCT dp.paper_key) FROM document_papers dp
                       JOIN documents d ON d.id=dp.document_id JOIN papers p ON p.key=dp.paper_key WHERE d.active=1
                       AND d.retired=0 AND d.kind='source' AND d.outcome='ok' AND {condition} AND {p_condition}""",
                [*args, *p_args],
            ).fetchone()[0]
            failures = c.execute(
                f"SELECT COUNT(*) FROM documents d WHERE d.active=1 AND d.retired=0 AND d.outcome!='ok' AND {condition}",
                args,
            ).fetchone()[0]
            return dict(
                papers=papers,
                papers_with_full_text=full,
                papers_missing_full_text=max(0, papers - full),
                artifacts_by_kind=counts,
                extraction_failures=failures,
            )

    def envelope(self, *, owner=None, **values):
        return dict(
            schema_version=SCHEMA_VERSION,
            corpus_revision=self.revision(owner=owner),
            coverage=self.coverage(owner),
            warnings=[],
            errors=[],
            **values,
        )

    def search(
        self,
        query,
        *,
        owner=None,
        kind=None,
        paper=None,
        episode=None,
        date_from=None,
        date_to=None,
        availability=None,
        limit=10,
        documents=None,
        save=True,
    ):
        if (
            not isinstance(query, str)
            or not query.strip()
            or len(query) > 1000
        ):
            raise CorpusError(
                "invalid_query", "Supply 1-1000 query characters"
            )
        if not isinstance(limit, int) or not 1 <= limit <= 50:
            raise CorpusError(
                "invalid_limit", "Limit must be between 1 and 50"
            )
        phrase = query.startswith('"') and query.endswith('"')
        tokens = re.findall(r"\w+", query.lower(), re.UNICODE)
        tokens = [x for x in tokens if phrase or x not in STOP_WORDS][:32]
        if not tokens:
            raise CorpusError(
                "invalid_query", "Query contains no searchable terms"
            )
        match = (
            ('"' + " ".join(tokens) + '"')
            if phrase
            else " OR ".join('"' + x + '"' for x in tokens)
        )
        condition, args = acl("d", owner)
        filters, params = ["d.retired=0", condition], list(args)
        if documents is None:
            filters.append("d.active=1")
        else:
            filters.append(
                "d.id IN (" + ",".join("?" for _ in documents) + ")"
            )
            params.extend(documents)
        if kind:
            filters.append("d.kind=?")
            params.append(kind)
        if paper:
            paper = self.paper(paper, owner=owner)["paper"]["key"]
            filters.append(
                "EXISTS(SELECT 1 FROM document_papers dp WHERE dp.document_id=d.id AND dp.paper_key=?)"
            )
            params.append(paper)
        if episode:
            filters.append(
                "EXISTS(SELECT 1 FROM document_episodes de WHERE de.document_id=d.id AND de.episode_key=?)"
            )
            params.append(episode)
        if availability == "full_text":
            filters.append("d.kind='source' AND d.outcome='ok'")
        elif availability not in (None, "any"):
            raise CorpusError(
                "invalid_filter", "Availability is any or full_text"
            )
        for value, operator in ((date_from, ">="), (date_to, "<=")):
            if value:
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                    raise CorpusError("invalid_date", "Dates use YYYY-MM-DD")
                filters.append(f"json_extract(d.metadata,'$.date'){operator}?")
                params.append(value)
        with self.connection() as c:
            matches = []
            for principal in ([None, owner] if owner else [None]):
                table = self._ensure_fts(c, principal)
                rows = c.execute(
                    f"""SELECT ch.id,ch.ordinal,d.id AS doc_id,bm25({table},1,3,0) AS rank,
                         snippet({table},0,'','',' … ',48) AS excerpt FROM {table}
                         JOIN chunks ch ON ch.id={table}.chunk_id JOIN documents d ON d.id=ch.document_id
                         WHERE {table} MATCH ? AND {' AND '.join(filters)} ORDER BY rank,ch.id LIMIT 1000""",
                    [match, *params],
                ).fetchall()
                matches.extend(rows)
            matches.sort(key=lambda r: (r["rank"], r["id"]))
            seen, selected, ordinals = {}, [], {}
            for row in matches:
                if seen.get(row["doc_id"], 0) >= 2:
                    continue
                if any(
                    abs(row["ordinal"] - ordinal) <= 1
                    for ordinal in ordinals.get(row["doc_id"], [])
                ):
                    continue
                ordinals.setdefault(row["doc_id"], []).append(row["ordinal"])
                seen[row["doc_id"]] = seen.get(row["doc_id"], 0) + 1
                selected.append(
                    dict(
                        id=row["id"], score=row["rank"], excerpt=row["excerpt"]
                    )
                )
                if len(selected) == 200:
                    break
            set_id = "set-" + uuid.uuid4().hex
            if not save:
                hits = [
                    self._hit(
                        c,
                        item["id"],
                        owner,
                        item["score"],
                        item["excerpt"],
                        paper,
                    )
                    for item in selected[:limit]
                ]
                return self.envelope(
                    owner=owner,
                    query=query,
                    result_set_id=None,
                    results=[h for h in hits if h is not None],
                    next_offset=None,
                    status="ok" if hits else "not_found_in_harvested_corpus",
                )
            c.execute(
                "DELETE FROM result_sets WHERE expires<?", (time.time(),)
            )
            c.execute(
                "DELETE FROM result_sets WHERE principal=? AND id NOT IN (SELECT id FROM result_sets WHERE principal=? ORDER BY rowid DESC LIMIT 4999)",
                (owner or "public", owner or "public"),
            )
            c.execute(
                "INSERT INTO result_sets VALUES (?,?,?,?,?,?)",
                (
                    set_id,
                    owner or "public",
                    self.revision(c, owner),
                    time.time() + RESULT_TTL_SECONDS,
                    query,
                    encoded(selected),
                ),
            )
        result = self.result_set(
            set_id, owner=owner, limit=limit, paper=paper, documents=documents
        )
        result["status"] = (
            "ok" if selected else "not_found_in_harvested_corpus"
        )
        return result

    def result_set(
        self,
        set_id,
        *,
        owner=None,
        offset=0,
        limit=10,
        paper=None,
        documents=None,
    ):
        if (
            not isinstance(offset, int)
            or not 0 <= offset <= 200
            or not 1 <= limit <= 50
        ):
            raise CorpusError(
                "invalid_page", "Page is outside the saved result bounds"
            )
        with self.connection() as c:
            row = c.execute(
                "SELECT * FROM result_sets WHERE id=? AND principal=?",
                (set_id, owner or "public"),
            ).fetchone()
            if row is None or row["expires"] < time.time():
                raise CorpusError(
                    "result_set_unavailable",
                    "Result set is missing, expired or inaccessible",
                )
            selected = json.loads(row["hits"])
            hits = []
            for item in selected:
                hit = self._hit(
                    c, item["id"], owner, item["score"], item["excerpt"], paper
                )
                if hit is not None and (
                    documents is None or hit["document_id"] in documents
                ):
                    hits.append(hit)
            next_offset = (
                offset + limit if offset + limit < len(hits) else None
            )
            return self.envelope(
                owner=owner,
                query=row["query"],
                result_set_id=set_id,
                snapshot_revision=row["revision"],
                expires_at=row["expires"],
                results=hits[offset : offset + limit],
                next_offset=next_offset,
            )

    def read(
        self,
        document_id,
        *,
        section=None,
        owner=None,
        paper=None,
        limit=MAX_READ_CHARS,
    ):
        if not re.fullmatch(r"doc-[0-9a-f]{32}", document_id):
            raise CorpusError(
                "document_unavailable", "Use a document ID returned by search"
            )
        if not isinstance(limit, int) or not 1 <= limit <= MAX_READ_CHARS:
            raise CorpusError(
                "invalid_limit", "Read limit exceeds the bounded document size"
            )
        with self.connection() as c:
            rows = c.execute(
                "SELECT id,text,ordinal FROM chunks WHERE document_id=? ORDER BY ordinal",
                (document_id,),
            ).fetchall()
            results, remaining = [], limit
            for row in rows:
                if section is not None and str(row["ordinal"]) != str(section):
                    continue
                hit = self._hit(c, row["id"], owner, paper=paper)
                if hit is None:
                    continue
                hit["text"] = row["text"][:remaining]
                hit.pop("excerpt")
                results.append(hit)
                remaining -= len(hit["text"])
                if remaining <= 0:
                    break
            if not results:
                raise CorpusError(
                    "document_unavailable",
                    "Document or section is unavailable in this scope",
                )
            return self.envelope(
                owner=owner, results=results, truncated=remaining <= 0
            )

    def grep(
        self,
        pattern,
        set_id,
        *,
        owner=None,
        regex=False,
        limit=20,
        paper=None,
        documents=None,
    ):
        if not isinstance(pattern, str) or not pattern or len(pattern) > 256:
            raise CorpusError(
                "invalid_pattern", "Pattern must contain 1-256 characters"
            )
        if not isinstance(limit, int) or not 1 <= limit <= 50:
            raise CorpusError(
                "invalid_limit", "Limit must be between 1 and 50"
            )
        compiled = None
        if regex:
            import regex as regex_engine

            try:
                compiled = regex_engine.compile(
                    pattern, regex_engine.IGNORECASE
                )
            except regex_engine.error as exc:
                raise CorpusError("invalid_pattern", str(exc)) from exc
        results = []
        start = time.monotonic()
        for offset in range(0, 200, 50):
            page = self.result_set(
                set_id,
                owner=owner,
                offset=offset,
                limit=50,
                paper=paper,
                documents=documents,
            )
            for hit in page["results"]:
                passage = self.read(
                    hit["document_id"],
                    section=hit["locator"]["section"],
                    owner=owner,
                    paper=paper,
                )["results"][0]
                try:
                    found = (
                        compiled.search(passage["text"], timeout=0.02)
                        if compiled
                        else pattern.lower() in passage["text"].lower()
                    )
                except TimeoutError as exc:
                    raise CorpusError(
                        "pattern_timeout", "Regex exceeded its time limit"
                    ) from exc
                if found:
                    results.append(passage)
                if len(results) >= limit or time.monotonic() - start > 1:
                    return self.envelope(
                        owner=owner,
                        result_set_id=set_id,
                        results=results,
                        truncated=True,
                    )
            if page["next_offset"] is None:
                break
        return self.envelope(
            owner=owner, result_set_id=set_id, results=results, truncated=False
        )

    def paper(self, identity, *, owner=None):
        key = source_identity(identity)[0]
        condition, args = acl("p", owner)
        with self.connection() as c:
            row = c.execute(
                f"SELECT p.* FROM papers p WHERE p.key=? AND {condition}",
                [key, *args],
            ).fetchone()
            if row is None:
                a_condition, a_args = acl("a", owner)
                row = c.execute(
                    f"""SELECT p.* FROM papers p JOIN aliases a ON a.paper_key=p.key
                       WHERE a.alias=? AND {condition} AND {a_condition}""",
                    [identity, *args, *a_args],
                ).fetchone()
            if row is None:
                raise CorpusError(
                    "paper_unavailable", "Paper is not available in this scope"
                )
            key = row["key"]
            d_condition, d_args = acl("d", owner)
            documents = [
                dict(r)
                for r in c.execute(
                    f"""SELECT d.id,d.kind,d.source_url,d.version,d.sha256,d.outcome,d.error,d.active,d.rights,d.parser_version,d.fetched_at,
                         json_extract(d.metadata,'$.original_sha256') AS original_sha256
                         FROM documents d JOIN document_papers dp ON dp.document_id=d.id
                         WHERE dp.paper_key=? AND d.retired=0 AND {d_condition}""",
                    [key, *d_args],
                )
            ]
            e_condition, e_args = acl("e", owner)
            episodes = [
                dict(r)
                for r in c.execute(
                    f"""SELECT e.key,e.title,e.url,e.date FROM episodes e
                        JOIN episode_papers ep ON ep.episode_key=e.key WHERE ep.paper_key=? AND {e_condition}""",
                    [key, *e_args],
                )
            ]
            releases = (
                self.mcp_list(paper=key, summaries=True)["releases"]
                if row["visibility"] == "public"
                else []
            )
            return self.envelope(
                owner=owner,
                paper=dict(
                    key=key, title=row["title"], **json.loads(row["metadata"])
                ),
                documents=documents,
                episodes=episodes,
                releases=releases,
            )

    def mcp_list(self, *, paper=None, limit=None, offset=0, summaries=False):
        with self.connection() as c:
            rows = c.execute(
                "SELECT r.* FROM releases r JOIN papers p ON p.key=r.paper_key WHERE p.visibility='public'"
                + (" AND r.paper_key=?" if paper else "")
                + " ORDER BY r.paper_key,r.id",
                (paper,) if paper else (),
            ).fetchall()
            releases = []
            for row in rows:
                manifest = json.loads(row["manifest"])
                if manifest.get("withdrawn_before_publication"):
                    continue
                versions = manifest.get("source_versions", [])
                visible = []
                for version in versions:
                    allowed = c.execute(
                        "SELECT 1 FROM documents WHERE id=? AND visibility='public' AND retired=0",
                        (version["id"],),
                    ).fetchone()
                    if allowed:
                        visible.append(version)
                if versions and not visible:
                    continue
                manifest["source_versions"] = visible
                manifest["episode_snapshot"] = [
                    e
                    for e in manifest.get("episode_snapshot", [])
                    if c.execute(
                        "SELECT 1 FROM episodes WHERE key=? AND visibility='public'",
                        (e["key"],),
                    ).fetchone()
                ]
                releases.append(
                    dict(
                        manifest,
                        release_id=row["id"],
                        status=row["status"],
                        capability=row["capability"],
                        paper_key=row["paper_key"],
                    )
                )
            if summaries:
                releases = [release_summary(r) for r in releases]
            if limit is not None:
                if not 1 <= limit <= 100 or not 0 <= offset <= 100000:
                    raise CorpusError(
                        "invalid_page", "Catalog page exceeds its bounds"
                    )
                next_offset = (
                    offset + limit if offset + limit < len(releases) else None
                )
                return dict(
                    schema_version=SCHEMA_VERSION,
                    corpus_revision=self.revision(c),
                    releases=releases[offset : offset + limit],
                    next_offset=next_offset,
                )
            return dict(
                schema_version=SCHEMA_VERSION,
                corpus_revision=self.revision(c),
                releases=releases,
            )

    def status(self, owner=None):
        with self.connection() as c:
            row = c.execute(
                "SELECT value FROM meta WHERE key='last_sync'"
            ).fetchone()
        return self.envelope(
            owner=owner,
            last_successful_sync=json.loads(row[0]) if row else None,
            status="ready",
            scope="owner" if owner else "public",
        )
