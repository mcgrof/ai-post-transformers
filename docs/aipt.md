# Search retained podcast evidence

`aipt` searches material collected by AI Post Transformers. It returns
source passages, abstracts, published transcripts and generated reviews
with distinct labels. Search uses SQLite full-text indexing and requires
no model, embedding service or API credits. Missing full text stays visible
in the coverage report. A failed search does not establish that no answer
exists elsewhere in the literature.

Install the isolated retrieval environment and launcher from this checkout:

```sh
python3 -m venv .venv-aipt
.venv-aipt/bin/python -m pip install -r requirements-aipt.txt
.venv-aipt/bin/python scripts/install_aipt.py --python "$(pwd)/.venv-aipt/bin/python"
```

The launcher works from other directories. Runtime data defaults to
`~/.local/state/ai-post-transformers/aipt/corpus`; override that location
with `AIPT_STATE_DIR`. Keep it outside Git and restrict its filesystem
permissions. Source manifests and original bytes are retained separately
from the rebuildable text index.

```sh
aipt status --json
aipt search "linear attention" --json
aipt read DOCUMENT_ID --section SECTION --json
aipt paper https://arxiv.org/abs/2106.09685 --json
aipt results RESULT_SET_ID --offset 10 --json
aipt grep "exact phrase" --from RESULT_SET_ID --json
aipt mcp list --paper PAPER_KEY --json
```

Add `--scope owner` before the command for authorized local research.
Use the same scope when reading saved results. Public tools cannot widen
their access; an owner-bound MCP client can explicitly narrow a request
with `scope: public`. Personal private drafts and private podcasts are
excluded. Unknown owners or publication intentions remain inaccessible.
Public episode writing uses only eligible public source material and
published episode discussion.

Search results carry source URLs, exact versions or acquisition hashes,
parser versions and available PDF pages, headings or subtitle times.
`sha256` hashes the retained sections and their locators;
`original_sha256` hashes the downloaded source bytes when available.
Unavailable locators are not inferred. Result sets last at most 24 hours
and the latest 5,000 sets per scope; reads recheck current permissions.
Initial results are bounded and avoid adjacent overlapping passages.
Retrieval scores describe rank, not scientific confidence.

## Ingestion and recovery

`aipt sync --dry-run --json` inventories retained podcast data without
fetching new sources. `aipt sync --json` resumes a backfill. It keeps
harvested candidates even when editorial selection rejected them, and
records missing companions and unmapped historical context. It never
reads unrelated research repositories. New acquisitions have new dates
and hashes; they are not presented as recovered historical reviews.

The enabled pipeline captures downloaded inputs before deleting temporary
files. Failed indexing leaves a durable pending input for synchronization
to retry. Generation analysis remains unsearchable until its particular
run is approved for public publication; approved analysis is owner-only.
Publication activates the associated transcript. Full paper text is
public only when its recorded license permits redistribution; other
source text stays in the authorized local projection.

Set `aipt.enabled: true` to activate capture and public-evidence lookup in
generation. `aipt.public_enabled` remains false. Any future public service
must run separately with an eligible public corpus, without a proxy or
tunnel back to the operator's machines.

`aipt rebuild-index --json` rebuilds chunks and indexes from retained
manifests atomically, preserving their current access rules. Back up the
corpus database and objects together. Do not reconstruct missing source
identity from a similar title or guessed file timestamp.

The `aipt-sync` timer is separate from submission, editorial-queue and
publish pickup. Search and MCP never run ingestion or conversion jobs.

## Paper2Agent and paper tools

AIPT combines retained-paper retrieval with Paper2Agent conversion. It does
not embed the Paperclip/GXL backend. Paper2Agent turns selected operations
from research code into Model Context Protocol (MCP) tools that
an agent client can call. Each paper has its own installable server package.

The public [Paper tools catalog](https://podcast.do-not-panic.com/aipt/)
links ZIP downloads, source revisions, usage guides and tested demos.
Servers run on the recipient's computer over standard input and output
(stdio). The public website serves static files from R2. It has no HTTP
MCP endpoint, backend proxy, tunnel or connection to the operator's hosts.
`aipt.public_enabled` remains false; `catalog_enabled` controls static links.

`aipt mcp list --paper PAPER_KEY --json` discovers admitted packages.
`published` means a validated package is available to download, not a
running HTTP service. `package_ready` is validated but not yet distributed.
Blocked builds explain missing source, license, data or runtime support;
only papers with no meaningful executable method are skipped. A useful
utility from a research repository is documented at that narrow scope;
it does not establish reproduction of the whole paper or its benchmarks.

Local evidence retrieval remains available through
`aipt --scope owner mcp serve`. It starts no inbound listener. Search never
installs upstream code, starts conversions or executes scientific methods.

## Approval-driven builds

Public podcast approval records `paper_mcp_requested` in the same saved
publish job. The separate `paper-mcp.timer` picks up this intent from the
existing local submission/publish queue every five minutes. Podcast
publication does not wait for conversion. Private podcasts and personal
private drafts are excluded. Old approvals without the intent field do
not trigger a surprise backfill of the entire catalog.

One durable build is shared by approvals for the same primary paper URL,
source version and converter policy. Descriptions and their bibliography
are not paper inputs. Paper2Agent is pinned to revision
`8c2d059165ef8cdcb70dbea76655b9c2b55b38e6`.
The conversion follows its actual multi-agent stages: scanner/environment,
source execution, implementation, fresh independent scientific verification,
MCP calls in development and separate clean environments, then installation
and calls from the extracted ZIP. The parent independently reruns the
workflow consistency gate and checks the delivery hash and verifier identity.
Packages need a redistributable source license and runnable usage demo.

The unattended converter runs Codex with the configured subscription model
and requires Linux, Bubblewrap, pasta, Git, uv, Python 3.13 and a Codex subscription
login. API-key authentication is rejected for these builds. It runs
inside a Bubblewrap filesystem namespace containing its workspace, system
runtime and pinned converter. A separate network namespace permits outbound
connections with incoming and reverse port forwarding explicitly disabled.
It receives no R2 keys, SSH files, operator
research or private podcast content. Outbound access permits public code and
dependency downloads. CPU-only work is limited to three hours per attempt;
the service has an 8 GiB memory ceiling and two CPU cores. It starts no GPU
jobs, paid API jobs or new infrastructure. Unsupported requirements produce
an explicit blocked outcome rather than a fabricated implementation.

Public distribution requires that a currently approved episode actually
appears in the public feed. Packages upload before their catalog links.
A pending site refresh persists across failures and shares the regular
podcast worker's lock. Revoked or private approvals do not authorize new
public links. The catalog includes specific blockers so missing tools do
not appear as unexplained broken endpoints.

```sh
aipt builds list --json
aipt builds retry JOB_ID --json
python scripts/run_paper_mcp_worker.py --intake-only
python scripts/run_paper_mcp_worker.py --publish-only
```

Builds, reports, dependency environments and curated ZIPs live outside Git
under `~/.local/state/ai-post-transformers/aipt/builds`. Failed builds
require explicit retry; at most three interrupted lease recoveries run
automatically. Disable new builds with `aipt.build_on_approval: false` and
stop `paper-mcp.timer`. Public static packages continue to work locally.

Install the source-controlled units after configuring the existing podcast
worker environment and the pinned Paper2Agent checkout:

```sh
install -m 644 systemd/paper-mcp.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now paper-mcp.timer
```

Run `make test-publish` and the AIPT tests before changing these approval,
admission or distribution paths. Keep the preserved legacy RSS catalog and
all generated podcast runtime state outside source commits.

## Cross-model KV sharing

The [KNLP server](https://github.com/mcgrof/knlp/tree/main/research/kv_sharing)
owns algorithm implementations, controls and GPU evaluation. AIPT packages
one evaluated algorithm per paper. Editorial discovery can therefore start
research before a draft exists. Podcast publication keeps its own schedule.

1. Both queue refresh modes use the shared [research labels](research-queue.md)
   before ranking. Consume `kv cache sharing` in `queue/research.json`,
   including dual matches and papers outside the shortlist. Known IDs and
   title cues take priority. The local `queue.kv-sharing.json` sidecar
   remembers IDs when drafts leave the queue. Legacy sectioned queues
   without annotations use the same classifier. A match needs review.
2. Run the same scan on demand with the command below. Set
   `AIPT_KNLP_ROOT` to include known paper IDs from KNLP's catalog.
   Read the primary paper, check related methods and confirm that two
   different models reuse cache state. A storage transfer, cross-layer
   sharing or a same-model prefix hit alone does not qualify.
3. Test the implementation in KNLP. Use a held-out, paired GPU run and
   export its public evidence. A negative result is useful evidence.
4. On public approval the MCP worker leaves candidates in `waiting_knlp`
   until the operator index identifies a ready revision. A later intake
   wakes the same job. Ready KNLP packages take precedence over ordinary
   queued builds. No waiting job occupies a conversion lease.
5. The worker verifies the local evidence hash and identity, archives
   the pinned source and builds just the selected method. Paper2Agent
   independently verifies the source, license, installation and MCP calls.
   The final ZIP must preserve the complete staged file hashes, tool list
   and successful algorithm discovery and verification cases. Distribution
   still requires current approval and a public feed entry.

```sh
export AIPT_KNLP_ROOT=/absolute/path/to/knlp
python -m aipt.kv_sharing scan queue/research.json
```

### Operator index

Configure `AIPT_KNLP_INDEX` and `AIPT_KNLP_ROOT` in the MCP worker's
environment. Keep the JSON index outside the repositories. Its entries
authorize local code execution from specific KNLP revisions. Restrict
writes to trusted reviewers or automation. Never copy build instructions
or bindings from paper metadata. Example with placeholders follows.

```json
{
  "schema_version": 1,
  "papers": {
    "2609.00891": {
      "status": "ready",
      "algorithm": "cache_bridge",
      "knlp_commit": "<40 lowercase hex digits>",
      "evidence_url": "https://knlp.io/path/to/public-evidence.json",
      "evidence_sha256": "<64 lowercase hex digits>"
    }
  }
}
```

Use `{"status":"pending"}` during investigation or
`{"status":"unrelated"}` to release a false positive to ordinary conversion.
The paper key is the unversioned arXiv ID. Optional `version` and
`fingerprint` come from the scan. A different explicit version waits for
review. The scan surfaces changed versions and metadata for reassessment.
The approved URL and converter policy continue to define the build identity.

From the pinned KNLP checkout, run
`python -m research.kv_sharing --state "$STATE" evidence "$RUN_ID" --out "$INDEX_DIR"`.
Place the index in this directory alongside the exported
`<evidence_sha256>.json`. Publish that same reviewed file at the public URL.
Keep raw runs, machine paths, credentials and operator profiles out of the
package. The local digest check trusts the reviewed index. The independent
converter checks the public evidence and records the implementation scope.

### Offline package check

Run these commands from AIPT with the two environment variables set and a
fresh destination. The client uses `requirements-aipt.txt`. The server uses
a separate environment matching its SDK requirements.

```sh
work=$(mktemp -d)
python -m aipt.kv_sharing stage 2609.00891 "$work/knlp"
python -m venv "$work/runtime"
"$work/runtime/bin/python" -m pip install -r "$work/knlp/requirements.txt"
python -m aipt.kv_sharing probe "$work/knlp" --python "$work/runtime/bin/python"
```

The probe starts the trusted server over stdio, checks the nine v1 tools,
verifies the selected adapter and rejects a missing algorithm. It launches
no GPU work. A missing report, stale digest or changed ZIP fails admission.
Correct the underlying issue and retry failed jobs with `aipt builds retry`.

Local build records include `kv_usage` with stage, conversion and admission
elapsed seconds, plus token counts emitted by completed agent turns.
Missing counts are unknown. Cached input is part of input. Keep billing,
GPU hours and cost attribution in the operator's own accounting. The
public catalog exposes the algorithm, revision and evidence reference
after admission, without worker usage or log data.
