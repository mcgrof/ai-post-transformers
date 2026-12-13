# SPDX-License-Identifier: MIT
"""Classify eligible papers before editorial selection, or replay saved queues."""

import argparse
import json
import re
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from aipt.store import source_identity
from research_labels import LABELS, VERSION, classify_paper

RSS_NS = "https://podcast.do-not-panic.com/ns/research/1"
RSS_LIMIT = 4 * 1024 * 1024
ET.register_namespace("aipt", RSS_NS)


def _candidate(paper):
    """Export only public paper metadata, never editorial or operator state."""
    key, url, version = source_identity(
        paper.get("arxiv_url") or paper.get("url") or paper["arxiv_id"]
    )
    base = key.removeprefix("arxiv-")
    if not key.startswith("arxiv-") or paper["arxiv_id"] != base:
        raise ValueError("expected matching arXiv base ID and source URL")
    versioned = base + version if version != "unversioned" else ""
    return {
        "arxiv_id": base, "arxiv_id_versioned": versioned, "url": url,
        "title": paper["title"], "abstract": paper.get("abstract") or "",
    }


def classify_queue(papers):
    """Annotate the input dictionaries without changing order, scores or badges."""
    public = [p for p in papers if p.get("visibility", "public") == "public"]
    candidates = [_candidate(p) for p in public]
    counts = dict.fromkeys(LABELS, 0)
    matched = 0
    wall, cpu = time.perf_counter_ns(), time.process_time_ns()
    for paper, row in zip(public, candidates):
        research = classify_paper(row["title"], row["abstract"])
        for label in research["labels"]:
            counts[label] += 1
        matched += bool(research["labels"])
        other = [s for s in paper.get("labels", []) if s not in LABELS]
        paper["labels"] = row["labels"] = other + research["labels"]
        paper["research"] = row["research"] = research
        paper["arxiv_id_versioned"] = row["arxiv_id_versioned"]
    elapsed_ms = (time.perf_counter_ns() - wall) / 1e6
    cpu_ms = (time.process_time_ns() - cpu) / 1e6
    return {
        "schema_version": 1,
        "metrics": {
            "papers": len(public), "classified": len(candidates),
            "matched": matched, "counts": counts,
            "elapsed_ms": elapsed_ms, "cpu_ms": cpu_ms,
        },
        "candidates": candidates,
    }


def write_snapshot(snapshot, path):
    """Publish a complete local pass atomically for concurrent readers."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    out = tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    )
    tmp = Path(out.name)
    try:
        with out:
            json.dump(snapshot, out, ensure_ascii=False)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _extension(parent, name, data):
    element = ET.SubElement(parent, f"{{{RSS_NS}}}{name}")
    element.text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return element


def add_research_rss(rss, snapshot):
    """Keep RSS items intact. Publish extra matches outside the ranked list."""
    channel = rss.find("channel")
    remaining = {r["arxiv_id"]: r for r in snapshot["candidates"]}
    entries = []
    for item in channel.findall("item"):
        row = remaining.pop(item.findtext("guid"), None)
        if row:
            entries.append((item, "research", row))
    entries.extend((channel, "candidate", row) for row in remaining.values()
                   if row["research"]["labels"])

    # Retain labels before spending space on full abstracts. Account for
    # UTF-8 and XML escaping and reserve room for metrics and the declaration.
    ET.indent(rss)
    available = RSS_LIMIT - len(ET.tostring(rss, encoding="utf-8")) - 2048
    retained = []
    for parent, name, row in entries:
        data = {key: row[key] for key in (
            "arxiv_id", "arxiv_id_versioned", "title", "url",
        )}
        data.update(row["research"])
        node = _extension(parent, name, data)
        size = len(ET.tostring(node, encoding="utf-8")) + 8
        if size > available:
            parent.remove(node)
            continue
        available -= size
        retained.append((node, data, row["abstract"], size))

    omitted = 0
    for node, data, abstract, size in retained:
        original = node.text
        node.text = json.dumps(dict(data, abstract=abstract), ensure_ascii=False,
                               separators=(",", ":"))
        extra = len(ET.tostring(node, encoding="utf-8")) + 8 - size
        if extra > available:
            node.text = original
            omitted += 1
        else:
            available -= extra
    _extension(channel, "metrics", {
        **snapshot["metrics"], "version": VERSION, "omitted_abstracts": omitted,
        "omitted_candidates": len(entries) - len(retained),
    })


def read_queue(path):
    """Replay only retained paper metadata. Never evaluate embedded scripts."""
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".xml":
        if "<!DOCTYPE" in text or "<!ENTITY" in text:
            raise ValueError("unsupported XML declaration")
        channel = ET.fromstring(text).find("channel")
        nodes = [item.find(f"{{{RSS_NS}}}research")
                 for item in channel.findall("item")]
        nodes.extend(channel.findall(f"{{{RSS_NS}}}candidate"))
        if not nodes or any(node is None for node in nodes):
            raise ValueError("legacy RSS truncates abstracts, use queue.json or HTML")
        rows = [json.loads(node.text) for node in nodes]
        if any("abstract" not in row for row in rows):
            raise ValueError("missing full abstracts, use the local research snapshot")
        return rows
    if path.suffix == ".html":
        match = re.search(r"\bconst\s+QUEUE\s*=\s*", text)
        if not match:
            raise ValueError("missing embedded queue")
        data, _ = json.JSONDecoder().raw_decode(text, match.end())
    else:
        data = json.loads(text)
    if data.get("schema_version") == 1:
        return data["candidates"]
    sections = {"bridge", "public", "memory", "monitor", "deferred", "out_of_scope"}
    if not data or not data.keys() <= sections:
        raise ValueError("expected a sectioned paper queue")
    return [paper for rows in data.values() for paper in rows]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.source.resolve() == args.output.resolve():
        parser.error("choose a different path to retain the original queue")
    snapshot = classify_queue(read_queue(args.source))
    write_snapshot(snapshot, args.output)
    print(json.dumps(snapshot["metrics"], sort_keys=True))


if __name__ == "__main__":
    main()
