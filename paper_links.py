"""Resolve citation titles against verified paper metadata, never guessed IDs.

The SQLite cache is local runtime state. Rendering only reads this cache;
network lookups happen explicitly during generation or a repair job.
"""

import html
import fcntl
import json
import re
import sqlite3
import sys
import time
import unicodedata
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import feedparser
import requests

CACHE_PATH = Path(__file__).parent / "paper_links.db"
USER_AGENT = "paper-feed/1.0 (+https://podcast.do-not-panic.com)"
SCHOLAR_URL = re.compile(r'https?://scholar\.google\.com/scholar\?[^\s<>"\']+')
INDEX_HOSTS = {"scholar.google.com", "openalex.org", "www.semanticscholar.org",
               "www.researchgate.net", "ci.nii.ac.jp", "cir.nii.ac.jp", "dblp.org"}


def title_key(title):
    text = unicodedata.normalize("NFKD", html.unescape(title or ""))
    return "".join(character for character in text.lower() if character.isalnum())


def title_variants(title):
    """Exact title plus explicitly supplied aliases and citation annotations."""
    title = title or ""
    result = [(title.strip(), False)]
    stripped = re.sub(r"\([^)]*\)", " ", title)
    if title_key(stripped) != title_key(title):
        result.append((stripped.strip(), True))
    for part in re.findall(r"\(([^)]+)\)", title):
        if len(part.split()) >= 4:
            result.append((part.strip(), True))
    # Bibliographies often abbreviate the same published title. Require the
    # citation's author evidence for these aliases, as for parenthetical ones.
    for variant, _ in list(result):
        if len(variant.split()) < 4:
            continue
        expanded = re.sub(r"\bLLMs\b", "large language models", variant, flags=re.I)
        expanded = re.sub(r"\bLLM\b", "large language model", expanded, flags=re.I)
        if title_key(expanded) != title_key(variant):
            result.append((expanded, True))
    return result


def _author_overlap(authors, hint):
    context = title_key(hint)
    if not context:
        return False
    for author in authors:
        if not isinstance(author, str):
            continue
        full = title_key(author)
        family = title_key(author.split()[-1]) if author.split() else ""
        if len(full) >= 6 and full in context:
            return True
        if len(family) >= 4 and family in context:
            return True
    return False


def _generic_title(title):
    return len((title or "").split()) <= 2 and len(title_key(title)) < 25


def _citation_hint(context):
    citation = re.split(r"(?:^|\s)\d+\.\s+", context)[-1]
    return citation.rsplit(" — ", 1)[-1] if " — " in citation else ""


class PaperLinkCache:
    def __init__(self, path=None):
        self.path = Path(path or CACHE_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS metadata (
                    identity TEXT PRIMARY KEY, title TEXT NOT NULL,
                    title_key TEXT NOT NULL, url TEXT NOT NULL,
                    provider TEXT NOT NULL, authors TEXT NOT NULL,
                    year TEXT, evidence TEXT NOT NULL, checked_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS metadata_title ON metadata(title_key);
                CREATE TABLE IF NOT EXISTS resolutions (
                    query TEXT PRIMARY KEY, url TEXT, identity TEXT,
                    match_kind TEXT, checked_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS request_clock (
                    provider TEXT PRIMARY KEY, last_request REAL NOT NULL
                );
            """)
            if conn.execute("PRAGMA user_version").fetchone()[0] < 1:
                conn.executemany("UPDATE metadata SET title_key=? WHERE identity=?",
                                 [(title_key(row["title"]), row["identity"])
                                  for row in conn.execute("SELECT identity,title FROM metadata")])
                conn.execute("DELETE FROM resolutions")
                conn.execute("PRAGMA user_version=1")

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            with conn:
                yield conn
        finally:
            conn.close()

    def add_records(self, records):
        with self.connect() as conn:
            for record in records:
                conn.execute("""
                    INSERT INTO metadata VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(identity) DO UPDATE SET title=excluded.title,
                    title_key=excluded.title_key, url=excluded.url,
                    authors=excluded.authors, year=excluded.year,
                    evidence=excluded.evidence, checked_at=excluded.checked_at
                """, (record["identity"], record["title"], title_key(record["title"]),
                      record["url"], record["provider"], json.dumps(record.get("authors") or []),
                      str(record.get("year", "")), json.dumps(record.get("evidence", {})), time.time()))

    def reserve_request(self, provider, interval):
        """Share the API request interval with other local generation jobs."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT last_request FROM request_clock WHERE provider=?",
                               (provider,)).fetchone()
            scheduled = max(time.time(), (row[0] + interval) if row else 0)
            conn.execute("INSERT OR REPLACE INTO request_clock VALUES (?, ?)",
                         (provider, scheduled))
        delay = scheduled - time.time()
        if delay > 0:
            time.sleep(delay)

    def defer_requests(self, provider, seconds):
        with self.connect() as conn:
            conn.execute("INSERT INTO request_clock VALUES (?, ?) "
                         "ON CONFLICT(provider) DO UPDATE SET last_request="
                         "MAX(request_clock.last_request, excluded.last_request)",
                         (provider, time.time() + seconds))

    @contextmanager
    def request_lock(self, provider):
        """Respect providers with a one-request concurrency limit as well."""
        folder = self.path.with_name(self.path.name + "-locks")
        folder.mkdir(exist_ok=True)
        with (folder / (provider + ".lock")).open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def match(self, title, author_hint=""):
        title = title or ""
        candidates = {}
        with self.connect() as conn:
            for variant, alias in title_variants(title):
                for row in conn.execute("SELECT * FROM metadata WHERE title_key=?",
                                        (title_key(variant),)):
                    authors = json.loads(row["authors"])
                    if _generic_title(row["title"]):
                        years = set(re.findall(r"\b(?:19|20)\d{2}\b", author_hint))
                        if (len(years) != 1 or row["year"] not in years
                                or not _author_overlap(authors, author_hint)):
                            continue
                    if alias and not _author_overlap(authors, author_hint):
                        continue
                    candidates[row["identity"]] = (dict(row), "alias" if alias else "exact")
            if not candidates and len(title.split()) <= 3 and len(title_key(title)) >= 8:
                for row in conn.execute("SELECT * FROM metadata WHERE title_key LIKE ?",
                                        (title_key(title) + "%",)):
                    if _generic_title(title):
                        years = set(re.findall(r"\b(?:19|20)\d{2}\b", author_hint))
                        if len(years) != 1 or row["year"] not in years:
                            continue
                    if _author_overlap(json.loads(row["authors"]), author_hint):
                        candidates[row["identity"]] = (dict(row), "author-confirmed-prefix")
        if len(candidates) > 1 and author_hint:
            years = set(re.findall(r"\b(?:19|20)\d{2}\b", author_hint))
            if len(years) == 1:
                dated = {k: v for k, v in candidates.items() if v[0]["year"] in years}
                if dated:
                    candidates = dated
            matching = {k: v for k, v in candidates.items()
                        if _author_overlap(json.loads(v[0]["authors"]), author_hint)}
            if matching:
                candidates = matching
        # Prefer the arXiv version when the same work also has a publisher DOI.
        arxiv = {k: v for k, v in candidates.items()
                 if v[0]["url"].startswith("https://arxiv.org/pdf/")}
        if arxiv:
            candidates = arxiv
        # A duplicate index record must not make a verified publisher or
        # proceedings link look ambiguous, or replace one search index with
        # another index when no actual paper location was found.
        candidates = {k: v for k, v in candidates.items()
                      if urlparse(v[0]["url"]).netloc.lower() not in INDEX_HOSTS}
        candidates = {v[0]["url"]: v for v in candidates.values()}
        if len(candidates) != 1:
            return None
        record, kind = next(iter(candidates.values()))
        record["match_kind"] = kind
        return record

    def save_resolution(self, query, record):
        self.save_resolutions({query: record})

    def save_resolutions(self, records):
        with self.connect() as conn:
            conn.executemany("INSERT OR REPLACE INTO resolutions VALUES (?, ?, ?, ?, ?)",
                [(query, record["url"] if record else None,
                  record["identity"] if record else None,
                  record.get("match_kind", "exact") if record else "unresolved", time.time())
                 for query, record in records.items()])

    def resolved_url(self, query):
        # A short generic name needs the authors/year of this particular cite.
        if _generic_title(query):
            return None
        record = self.match(query)
        return record["url"] if record else None


def _metadata_get(url, params, cache, provider, interval):
    with cache.request_lock(provider):
        return _metadata_get_locked(url, params, cache, provider, interval)


def _metadata_get_locked(url, params, cache, provider, interval):
    for attempt in range(3):
        cache.reserve_request(provider, interval)
        try:
            response = requests.get(url, params=params,
                                    headers={"User-Agent": USER_AGENT}, timeout=(10, 45))
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 2:
                raise
            cache.defer_requests(provider, 2 ** attempt)
            continue
        if response.status_code == 429 or response.status_code >= 500:
            if response.status_code == 429:
                default_delay = 120 if provider == "arxiv" else 10
            else:
                default_delay = 2 ** attempt
            retry_after = response.headers.get("Retry-After", "")
            try:
                delay = float(retry_after)
            except ValueError:
                try:
                    delay = parsedate_to_datetime(retry_after).timestamp() - time.time()
                except (ValueError, TypeError, OverflowError):
                    delay = default_delay
            cache.defer_requests(provider, max(1, delay))
            if attempt < 2:
                continue
        response.raise_for_status()
        return response


def fetch_arxiv_titles(titles, cache, *, response_path=None):
    """Fetch one batch of public title searches, respecting arXiv's interval."""
    terms = [f'ti:"{re.sub(chr(34), " ", title)}"' for title in titles if title.strip()]
    if not terms:
        return [], 0
    response = _metadata_get(
        "https://export.arxiv.org/api/query",
        {"search_query": " OR ".join(terms), "max_results": 1000},
        cache, "arxiv", 6.1)
    if response_path:
        Path(response_path).write_bytes(response.content)
    feed = feedparser.parse(response.content)
    records = []
    for entry in feed.entries:
        if "/abs/" not in entry.get("id", ""):
            continue
        identifier = entry.id.split("/abs/", 1)[1]
        identifier = re.sub(r"v\d+$", "", identifier)
        if not re.fullmatch(r"(?:\d{4}\.\d{4,5}|[\w.-]+/\d{7})", identifier):
            continue
        records.append({
            "identity": "arxiv:" + identifier, "title": " ".join(entry.title.split()),
            "url": "https://arxiv.org/pdf/" + identifier, "provider": "arxiv",
            "authors": [a.name for a in entry.get("authors", [])],
            "year": entry.get("published", "")[:4],
            "evidence": {"metadata_url": response.url, "id": entry.id},
        })
    cache.add_records(records)
    return records, int(feed.feed.get("opensearch_totalresults", len(records)))


def fetch_crossref_title(title, cache, *, response_path=None):
    response = _metadata_get(
        "https://api.crossref.org/works",
        {"query.title": title, "rows": 10,
                "select": "DOI,title,author,published,URL,link"},
        cache, "crossref", 1.1)
    if response_path:
        Path(response_path).write_bytes(response.content)
    records = []
    for item in response.json()["message"]["items"]:
        if not item.get("title") or not item.get("DOI"):
            continue
        if title_key(item["title"][0]) != title_key(title):
            continue
        records.append({
            "identity": "doi:" + item["DOI"], "title": item["title"][0],
            "url": "https://doi.org/" + item["DOI"], "provider": "crossref",
            "authors": [" ".join([a.get("given", ""), a.get("family", "")]).strip()
                        for a in item.get("author", [])],
            "year": str(item.get("published", {}).get("date-parts", [[""]])[0][0]),
            "evidence": {"metadata_url": response.url, "doi": item["DOI"]},
        })
    cache.add_records(records)
    return records


def fetch_openalex_titles(titles, cache, *, response_path=None):
    """Query the anonymous allowance; never create an account or use paid credit."""
    terms = ['"' + title.replace('"', ' ') + '"' for title in titles if title.strip()]
    if not terms:
        return [], 0, None
    response = _metadata_get(
        "https://api.openalex.org/works",
        {"search.title": " OR ".join(terms), "per-page": 200,
         "select": "id,doi,title,publication_year,authorships,locations,primary_location"},
        cache, "openalex", 1.1)
    if response_path:
        Path(response_path).write_bytes(response.content)
    data = response.json()
    records = []
    for work in data.get("results", []):
        arxiv_urls = set()
        for location in work.get("locations", []):
            for field in ("pdf_url", "landing_page_url"):
                url = canonical_arxiv_pdf(location.get(field))
                if url:
                    arxiv_urls.add(re.sub(r"v\d+$", "", url))
        doi = work.get("doi")
        url = next(iter(arxiv_urls)) if len(arxiv_urls) == 1 else doi
        if not url:
            primary = work.get("primary_location") or {}
            url = primary.get("landing_page_url") or primary.get("pdf_url")
        if not url or not work.get("title"):
            continue
        records.append({
            "identity": "openalex:" + work["id"].rsplit("/", 1)[-1],
            "title": work["title"], "url": url, "provider": "openalex",
            "authors": [a["author"]["display_name"] for a in work.get("authorships", [])
                        if a.get("author", {}).get("display_name")],
            "year": str(work.get("publication_year") or ""),
            "evidence": {"metadata_url": response.url, "openalex": work["id"], "doi": doi},
        })
    cache.add_records(records)
    remaining = float(response.headers.get("X-RateLimit-Remaining-USD", "0"))
    return records, data.get("meta", {}).get("count", 0), remaining


def scholar_query(url):
    parsed = urlparse(html.unescape(url or ""))
    if parsed.netloc.lower() != "scholar.google.com" or parsed.path != "/scholar":
        return None
    return parse_qs(parsed.query).get("q", [""])[0]


def canonical_arxiv_pdf(url):
    parsed = urlparse(url or "")
    if parsed.netloc.lower() not in ("arxiv.org", "www.arxiv.org", "export.arxiv.org"):
        return None
    match = re.fullmatch(
        r"/(?:abs|pdf|html)/((?:\d{4}\.\d{4,5}|[\w.-]+/\d{7})(?:v\d+)?)(?:\.pdf)?/?",
        parsed.path)
    return "https://arxiv.org/pdf/" + match.group(1) if match else None


def resolve_reference_urls(sources, *, cache=None, online=False):
    """Give references direct URLs; leave unknown works as citation text."""
    cache = cache or PaperLinkCache()

    def author_hint(source):
        return str(source.get("authors", "")) + " " + str(source.get("year", ""))

    pending = [s.get("title") or "" for s in sources
               if (not s.get("url") or scholar_query(s.get("url", "")) is not None)
               and s.get("title")
               and not cache.match(s.get("title", ""), author_hint(s))
               and not cache.resolved_url(s.get("title", ""))]
    if online and pending:
        try:
            for offset in range(0, len(pending), 40):
                fetch_arxiv_titles(pending[offset:offset+40], cache)
            for source in sources:
                title = source.get("title", "")
                if title in pending and not cache.match(title, author_hint(source)):
                    fetch_crossref_title(title, cache)
        except requests.RequestException as error:
            print(f"[Sources] Paper metadata unavailable: {error}", file=sys.stderr)
    output = []
    for source in sources:
        result = dict(source)
        supplied = source.get("url") or ""
        if supplied and scholar_query(supplied) is None:
            result["url"] = canonical_arxiv_pdf(supplied) or supplied
        else:
            record = cache.match(source.get("title", ""), author_hint(source))
            result["url"] = record["url"] if record else (
                cache.resolved_url(source.get("title", "")) or "")
        output.append(result)
    return output


def replace_scholar_links(text, cache=None, *, unresolved="keep"):
    """Replace verified searches; optionally leave unresolved citations unlinked."""
    if not text or "scholar.google.com" not in text:
        return text, {"resolved": 0, "unresolved": 0}
    cache = cache or PaperLinkCache()
    counts = {"resolved": 0, "unresolved": 0}

    def resolve(url, context=""):
        query = scholar_query(url)
        record = cache.match(query, _citation_hint(context)) if query else None
        replacement = record["url"] if record else (cache.resolved_url(query) if query else None)
        counts["resolved" if replacement else "unresolved"] += 1
        return replacement

    if re.search(r"<a\b", text, flags=re.I):
        from bs4 import BeautifulSoup, NavigableString
        soup = BeautifulSoup(text, "html.parser")
        for anchor in list(soup.find_all("a", href=True)):
            old_url = anchor["href"]
            if scholar_query(old_url) is None:
                continue
            context = []
            length = 0
            for previous in anchor.previous_elements:
                if isinstance(previous, NavigableString):
                    context.append(str(previous))
                    length += len(str(previous))
                if length >= 1500:
                    break
            replacement = resolve(old_url, " ".join(reversed(context)))
            if replacement:
                anchor["href"] = replacement
                if anchor.get_text(strip=True) == old_url:
                    anchor.string = replacement
            elif unresolved == "text":
                if "scholar.google.com" in anchor.get_text():
                    anchor.decompose()
                else:
                    anchor.unwrap()
        for node in list(soup.find_all(string=True)):
            if node.find_parent(["a", "script", "style"]):
                continue
            def replace_plain(match):
                replacement = resolve(match.group(0), str(node)[:match.start()])
                return replacement or ("" if unresolved == "text" else match.group(0))
            fixed = SCHOLAR_URL.sub(replace_plain, str(node))
            if fixed != str(node):
                node.replace_with(fixed)
        return str(soup), counts

    def substitute(match):
        replacement = resolve(match.group(0), text[:match.start()])
        return replacement or ("" if unresolved == "text" else match.group(0))

    # HTML replacements already handled anchor hrefs and visible link labels.
    # This pass also repairs raw URLs in plain-text descriptions.
    if "<a" not in text:
        text = SCHOLAR_URL.sub(substitute, text)
    return text, counts
