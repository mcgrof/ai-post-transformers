# Published-paper submission checks

Public submissions and Quick Generate reject a source paper already used
by a published public episode. The response includes `already_covered`
and `covered_episodes` with links; the form retains the submitted URLs
and shows those links. A mixed submission containing a covered paper is
rejected as a whole so its inputs are never silently changed.

Matching treats arXiv abs, PDF, HTML, versioned URLs and arXiv-issued DOI
URLs as the same paper. Other DOI and SSRN sources use their identifiers;
other URLs use a normalized exact URL. Related-paper citations in episode
descriptions do not establish coverage.

After publishing the feed, `gen-podcast.py` refreshes
`published-coverage.json` in the private admin bucket. The index includes
only episodes actually present in the feed, using their saved source
inputs, paper links and legacy source metadata. A unique exact scholarly
title can recover an older paper identity. Older episodes with no source
identifier or exact title match remain unknown rather than guessed.

An unavailable index stops public submission acceptance until restored.
The generation worker checks current local publication state again before
calling the generator, preventing work queued before publication from
generating a duplicate. Such submissions become `rejected` with
`rejection_reason: already_covered` and the matching episode links.

Private podcasts never contribute to public coverage or duplicate
responses. Private submissions stay owner-scoped. Explicit New Version
requests retain their existing revision workflow; this guard does not
delete or modify previously generated drafts.
