# Current character guidance in normal generation

Normal `generate_podcast_script()` now loads the current approved SOUL sections
for the configured hosts. Growth edges, load-bearing traits, forbidden behavior,
character tests and boundaries reach each dialogue part, the editorial rewrite
and any closing repair. Each selected profile carries its version and the
SHA-256 of its source bytes. Host assignment works in either A/B order.

Historical evolution logs, old quota targets, version tables and operator notes
are not prompt requirements. SOUL guidance cannot supply research facts, invented
personal memories, fabricated belief changes or unsourced prior-episode callbacks.
Factual grounding and comprehension outrank character performance. No profile,
voice, publication control or host identity is changed by this integration.

Set `podcast.soul_guidance_enabled: false` to return to configured host
personalities without SOUL guidance. Profile inputs are bounded to 64 KiB;
selected guidance is bounded to 8192 characters per host. Oversized or malformed
profiles produce a visible warning and retain configured personalities rather
than silently truncating character boundaries.

Offline regression tests drive the real generation, editing and closing path
with a stubbed LLM and external operations blocked. They also exercise rollback,
source digests, swapped hosts and exclusion of historical quotas. Passing these
tests proves prompt propagation, not improved listener experience. A comparison
of baseline and canary on the same public paper is still required before claiming
better character development. No episode was generated to validate this change.
