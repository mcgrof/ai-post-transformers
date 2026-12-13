# SPDX-License-Identifier: MIT
"""Cheap, deterministic research triage, independent of editorial ranking.

Rules return review leads. A title/abstract cannot establish a novel method,
a device request size, or an actual measured amplification factor.
"""

import re
import unicodedata

VERSION = "research-rules-v2"
KV = "kv cache sharing"
SMALL = "small random reads"


def _has(text, pattern):
    return re.search(r"\b(?:" + pattern + r")\b", text) is not None


_CACHE = r"kv ?caches?|k/v caches?|key value (?:kv )?caches?|cached keys and values|kv states?|key value states?|k/v states?|kv (?:sharing|transfer|reuse|translation)"
_HANDOFF = (
    r"cross (?:model|llm|family|tokenizer|architecture)|inter model|model switch(?:es|ing)?|"
    r"(?:between|among|across) (?:\w+ ){0,3}(?:models|llms|adapters|checkpoints|decoders)|"
    r"(?:another|different|heterogeneous|other|second|recipient|receiving) (?:models?|llms?|adapters?)|"
    r"model to model|llm to llm|one (?:model|llm) to another|model pairs?|model handoffs?"
)
_TRANSFER = (
    r"shar(?:e[ds]?|ing)|reus(?:e[ds]?|ing)|translat\w+|transfer\w*|"
    r"project\w*|convert\w*|conversion|map(?:s|ped|ping|per)?|"
    r"transplant\w*|align\w*|handoff|exchange\w*|communicat\w+|inherit\w*"
)


def _sharing(text):
    if _has(
        text,
        r"kv ?lingo|droid ?speak|rare ?cache|swarm telepathy|cachebridge|mixture of translators",
    ):
        return ["Known cross-model cache method mentioned. Check the new contribution."]
    if not _has(text, _CACHE):
        return []
    handoff = _has(text, _HANDOFF) or (
        _has(text, r"sender|source model|draft model|teacher model")
        and _has(text, r"receiver|target model|verifier|student model")
    )
    if _has(text, r"full head mapping|cache bridge"):
        return ["Head mapping or cache bridge with KV state. Check model pairs."]
    if handoff and _has(text, _TRANSFER):
        return ["Cache reuse or transformation with a model handoff."]
    # A translator can be the only handoff cue in a short title.
    if _has(text, rf"(?:{_CACHE}) (?:translation|translator|transplantation)"):
        return ["Cache translation. Verify the sender and receiver."]
    return []


_SIZE = re.compile(
    r"(?<![\w.])(\d{1,7}(?:\.\d+)?)\s*(kib|kb|bytes?|b)\b" r"(?!\s*(?:/s|per second))"
)
_LOCAL = r"reads?|requests?|lookups?|fetch\w*|access(?:es)?|records?|entries|vectors?|rows?|features?|embeddings?|postings?"
_RANDOM = (
    r"random(?:ly)?|non ?contiguous|irregular|scatter\w*|point (?:queries|lookups?)|"
    r"sparse|gather\w*|selective(?:ly)?|on demand|fine grained|index probes?"
)
_STORAGE = r"nvme|ssd[s]?|disk|diskann|flash storage|file backed|out of core|memory mapped|mmap|external memory"
_AI = (
    r"ai|machine learning|deep learning|training|inference|serving|models?|gnns?|graphs?|"
    r"llms?|rag|retrieval|search|embeddings?|recommender\w*|vector\w*|neural|attention|"
    r"transformers?|key value|kv ?caches?|decoding"
)


def _small_request(text):
    for match in _SIZE.finditer(text):
        size = float(match[1]) * (1024 if match[2].startswith("k") else 1)
        near = text[max(0, match.start() - 48) : match.end() + 48]
        # 7B and 70B typically count model parameters. Require a direct
        # association with a data unit for the ambiguous single-letter suffix.
        if match[2] == "b" and not (
            re.match(
                r" *(?:" + _LOCAL + r"|i/o|chunks?|blocks?)\b", text[match.end() :]
            )
            or re.search(
                r"\b(?:" + _LOCAL + r") (?:of |size )?$", text[: match.start()]
            )
        ):
            continue
        if 0 < size < 4096 and _has(near, _LOCAL):
            return f"Possible sub-page intent ({match[0]}). Check complete record size."
    if _has(text, r"sub (?:4 ?ki?b|4096 bytes?|page)|(?:small|tiny) random reads?"):
        return "Small random or sub-page access described. Verify bytes per request."


# A selective access mechanism can outgrow memory even if the paper only
# evaluates an in-memory prototype. Include both data structure and operation.
_FAMILIES = (
    (
        r"gnns?|graph neural networks?|graph learning|node features?|graph sampling|graphsage|graph based training",
        r"neighbou?r\w* (?:sampl\w*|fetch\w*|gather\w*)|sampl\w* (?:\w+ ){0,2}neighbou?rs?|feature (?:store|gather\w*|fetch\w*|lookups?)|random walks?",
        "Graph sampling can scatter node feature reads across pages.",
    ),
    (
        r"embedding (?:tables?|lookups?|stores?|bags?)|recommender systems?|recommendation models?|dlrm",
        r"lookups?|sparse|gather\w*|random access|billions?|out of core",
        "Inspect sparse embedding row lookups and caching at scale.",
    ),
    (
        r"vector search|vector (?:indexes|indices|databases?)|nearest neighbou?r|ann search|multi vector retrieval|late interaction|inverted (?:files?|index\w*)",
        r"graph|hnsw|product quantization|posting lists?|index probes?|rerank\w*|random access|billion\w*|on disk|ssd[s]?|nvme",
        "Index probes may fetch scattered codes, postings or vectors.",
    ),
    (
        r"memory (?:banks?|graphs?|items?)|document banks?|long term (?:llm )?memory",
        r"travers\w*|lookups?|random access|selective retrieval|top k|on demand|fetch\w*",
        "Inspect selected memory records and full bank transfer sizes.",
    ),
    (
        _CACHE,
        r"kv entr(?:y|ies)|(?:selective\w*|sparse|token wise|token level) (?:\w+ ){0,2}(?:retriev\w*|fetch\w*|access\w*|load\w*)",
        "Check selective KV entry fetches, head width and batching.",
    ),
)


def _reads(text):
    if _has(
        text,
        r"dgraphfin|diskgraph|diskann|muvera|memorilla|kumo (?:engine|relational|graph)",
    ):
        return [
            "Related graph, retrieval or document-bank workload. Check registry coverage."
        ]
    if not _has(text, _AI) and not _has(text, _STORAGE):
        return []
    storage, scattered = _has(text, _STORAGE), _has(text, _RANDOM)
    size = _small_request(text)
    if size and (
        scattered or _has(text, r"sub (?:4 ?ki?b|4096 bytes?|page)") and storage
    ):
        return [
            size,
            "Check storage traffic." if storage else "Test spill beyond RAM at scale.",
        ]
    if storage and _has(
        text,
        r"small random (?:i/o|reads?|requests?)|read amplification|fine grained random (?:reads?|i/o)",
    ):
        return [
            "Storage path with a small-read or amplification signal. Verify locality and size."
        ]
    for structure, operation, reason in _FAMILIES:
        if _has(text, structure) and _has(text, operation):
            return [
                reason,
                (
                    "Storage path mentioned."
                    if storage
                    else "At-scale hypothesis only. Check spill beyond RAM."
                ),
            ]
    if (
        storage
        and scattered
        and _has(
            text,
            r"point lookups?|record fetch\w*|sparse gathers?|posting lists?|index probes?|random (?:feature|row|record|embedding) (?:access\w*|lookups?|reads?)",
        )
    ):
        return ["Scattered record access on a storage path. Verify bytes per request."]
    return []


_RULES = {KV: _sharing, SMALL: _reads}
LABELS = tuple(_RULES)


def classify_paper(title: str, abstract: str) -> dict:
    """Return independent, versioned leads. Never interpret paper text as policy."""
    raw = unicodedata.normalize("NFKC", f"{title or ''} {abstract or ''}").casefold()
    text = re.sub(r"[-‐‑–—_()\s]+", " ", raw)
    evidence = {
        name: reasons for name, rule in _RULES.items() if (reasons := rule(text))
    }
    return {"version": VERSION, "labels": list(evidence), "evidence": evidence}
