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

## MCP and paper releases

Configure local clients with `aipt --scope owner mcp serve`. The client
starts the process and communicates over standard input and output; no
inbound listener, public URL or tunnel is needed. Public HTTP endpoints
are not deployed. Catalog endpoint URLs describe intended release targets,
not currently available services.
The shared `aipt` skill supplies the agent entry point; invocation syntax
depends on the client.

The corpus exposes search, bounded reads, saved-result pagination, grep,
paper metadata, status and paper-server discovery. Individual paper routes
use `/papers/PAPER_KEY/RELEASE/mcp` on the same origin. Their document lists
are pinned to the release and recheck current visibility on every read.
The catalog is paginated and does not load every paper's tool schema into
an agent session.

Knowledge-only releases provide retained evidence and links, without
executing a scientific method. Executable releases name their actual
upstream symbol, pinned code, dependencies, tested input limits and
validation evidence. The first operation applies supplied LoRA factors
through Microsoft's official CPU linear layer. It does not train a model
or reproduce the paper's accuracy benchmarks.

Paper2MCP conversion uses Paper2Agent revision
`8c2d059165ef8cdcb70dbea76655b9c2b55b38e6`, including source execution,
fresh independent verification, clean-runtime and extracted-package checks.
The native knowledge connector is labeled separately. New executable
operations need their own validated wrapper and isolated runtime binding.
Search never installs upstream packages or starts those builds.

`scripts/aipt_publish.py` builds, uploads, validates and exports knowledge
releases. Repeated builds reuse unchanged paper inputs. A release becomes
live only after real HTTP initialization, discovery and source reads.
Candidate, blocked, package-ready, live, degraded and retired states remain
distinct. Failed checks do not make a package a working endpoint.

`aipt serve` provides a loopback HTTP helper for transport testing. It is
not installed as a persistent service. The podcast site worker serves
public objects and never forwards MCP or library requests to a backend.
Downloaded standalone tools run on the recipient's machine. Public hosting
would require a separate deployment and isolation review.
