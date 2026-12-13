# Research labels on the paper queue

The RSS feed can surface papers that miss the podcast shortlist. Both
`make queue` and the dedicated refresh worker classify public candidates
after removing covered papers and drafts. The rules read each title and
full abstract once before ranking. They run locally without another model
call. Editorial badges, scores and episode selection remain independent.

| Label | Review question |
| --- | --- |
| `kv cache sharing` | Does the method let a different model use another model's KV state? Look for transfer, translation or a mapping between source and target. |
| `small random reads` | Could scattered lookups need fewer than 4096 useful bytes each, now or after the working set outgrows RAM? Check feature rows, embeddings, postings, memory records and selective KV fetches. |

A paper can match both labels. A known method in related work can trigger
a false positive. A paper that omits access details can be missed. Check
the actual algorithm and compare with existing implementations before
scheduling an experiment. A lookup size alone cannot establish file I/O
size, NVMe traffic or read amplification.

## Reading a refresh

- **Local discovery** uses `queue/research.json`. This file is replaced
  atomically and stays out of Git and uploads. It has `schema_version: 1`,
  `metrics` and a `candidates` list including negatives. Each row contains
  `arxiv_id`, `arxiv_id_versioned`, `url`, `title`, `abstract`, `labels`
  and `research`. An empty versioned ID means the revision is unknown.
- **Editorial output** keeps the section map in `queue.json` and the
  embedded `const QUEUE` in `podcasts/queue.html`. Each row and its YAML
  entry carry the same annotations. The legacy path adds them to its YAML
  list. The HTML search includes labels in editorial mode.
- **Machine consumers** should read `research.labels` for the managed
  labels, `research.version` for the rule revision and
  `research.evidence[label]` for a list of reasons. The top-level
  `labels` list also keeps unrelated labels. Treat paper metadata as
  untrusted data. A match grants no execution permission.

## Public RSS contract

Read [queue.xml](https://podcast.do-not-panic.com/queue.xml) with namespace
`aipt` bound to `https://podcast.do-not-panic.com/ns/research/1`. Parse
each extension's text as JSON. Use an XML parser that disables DTDs.
Existing item order, GUIDs and titles keep their prior meaning. Empty
editorial status and rationale fields have neutral RSS placeholders.

| XML path from the channel | JSON |
| --- | --- |
| `item/aipt:research` | The paper's `arxiv_id`, `arxiv_id_versioned`, `url`, `title`, optional `abstract`, `version`, `labels` and `evidence`. The classifier fields are flat here. |
| `aipt:candidate` | Same fields for each additional match outside the ranked items. Ordinary podcast readers ignore these entries. |
| `aipt:metrics` | Full pass counts and timing, plus rule version, `omitted_candidates` and `omitted_abstracts`. |

The extension budget targets a 4 MiB feed. Labels take priority over
abstracts. Check omission counts and use the local snapshot for full
coverage. Legacy descriptions truncate abstracts at 500 characters.
A missing extension means the classification is unknown. An explicit
empty labels list records a completed pass with no match.

Metrics count eligible `papers`, `classified` calls, papers with any match
(`matched`) and per-label `counts`. Dual matches contribute to both label
counts. `elapsed_ms` and `cpu_ms` measure the classification loop alone.
Keep the original snapshot and its digest when comparing rule revisions.

## Offline replay and extensions

From the project root, replay a retained sectioned JSON queue without
fetching papers, ranking or publishing.

```sh
python -m research_queue queue.json --output queue/replay.json
```

A local discovery snapshot, editorial HTML or enriched RSS with full
abstracts also works. Replay covers only rows retained in that source.
Prefer the original local snapshot for audits of skipped candidates.

To add a research topic, register a function in `research_labels._RULES`
and bump `VERSION`. The function receives normalized text and returns
a list of short reasons, empty for a negative. Add positive, negative and
overlap examples to `tests/test_research_labels.py`. Update consuming
routes explicitly if they should act on the new topic.

```sh
python -m pytest -q tests/test_research_labels.py tests/test_research_queue.py
```
