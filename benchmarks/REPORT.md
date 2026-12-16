# Changes-only read results

The opt-in mode substantially reduced repeated unchanged payloads. Read latency
was mixed. These are local acquisition measurements, not billed model cost or
end-to-end model performance.

![Five paired trials](results/live-comparison.png)

## Live Chrome: same checks as the earlier Codex benchmark

The December 16 reference benchmark supplied `run_mia.py`, `REPORT.md` and
`results.json`. Its three reference checks and `o200k_base` tokenizer
were reused: three exact reply texts plus weekday/time, ten preview names, and
the reply-presence check used before extraction/deduplication. These remain
three assertions on one loaded page, not ten independently opened conversations
or an autonomous message-monitor run. The external monitor CLI/dedup job and
actual model reasoning were not rerun here.

A new background tab opened the reference conversation using an existing
Chrome session because the original tab was being reused by another session.
No cookies were copied, no private site endpoints called, and no messages,
invitations or drafts were sent or edited. No raw private captures were retained.
Five rounds alternated full/changes ordering, with the same actor, tab and 100,000
limit on both modes. Full reads may truncate; incremental reads must fit a
complete bounded scope. This limit differs from the historical 16,000 limit.

| Check (five trials each) | Full median | Changes median | Full payload tokens | Changes tokens | Assertions full / changes | Timed focus changes |
|---|---:|---:|---:|---:|---:|---:|
| Single conversation | 111.5 ms | 107.6 ms | 2,703 | 48 | 5/5 / 5/5 | 0 |
| Ten previews | 109.5 ms | 103.8 ms | 2,703 | 48 | 5/5 / 5/5 | 0 |
| Reply presence / reconstructed state | 108.5 ms | 105.3 ms | 2,703 | 48 | 5/5 / 5/5 | 0 |

The unchanged payload reduction is **98.2%**. Median latency decreased **3.5%**,
**5.1%**, and **3.0%** respectively in this final-source run. The earlier run showed
mixed latency (including a 17.6% increase for the first check). These five-trial
measurements on a shared workstation are descriptive, not a statistically
established speedup. The final run followed the nested-loading readiness fix;
all trials and the original failed attempt are recorded. The chart preserves
upward individual slopes and original pairings, without sorting for improvement.

The cold baseline took **175.5 ms** and **2,612 result-payload tokens** in this run.
This setup cost is separate from warm reads. Opening the tab, hydration and
extension reload UI setup are excluded from steady-state read medians. The reload
setup temporarily changed focus; the 30 timed reads had **zero** focus changes.
The user/another session could still move focus outside the measured windows.

CLI read time includes Python startup, authenticated bridge work, DOM acquisition
and hashing/comparison. It excludes subsequent model processing. Local assertions
are timed separately. Live DOM-only execution time is unavailable through this
public CLI and is marked null, rather than inferred from end-to-end elapsed time.
The controlled fixtures separately measure DOM-only extraction inside the page.
No model-processing time, billed usage or dollar cost was measured.

Counts use the same `o200k_base` tokenizer for compact UTF-8 JSON result payloads
in both modes. Prompts, tool schemas, reasoning, context caching, response generation
and screenshots are excluded. UUID tokenization introduces small variations.
The earlier benchmark counted raw pretty-printed CLI envelopes: **109 ms / 2,929
Mia tokens** and **300 ms / 4,904 ChatGPT tokens**. Those historical numbers use a
different page layout, cap and serialization; they are reference measurements,
not a matched current model-cost or speed ratio. ChatGPT was not rerun.

## Generic pages and message mutations (controlled DOM)

The actual unpacked extension also ran in a clean headless browser on generated
generic content and synthetic LinkedIn Messaging. Every document request was
intercepted and fulfilled from fixtures; no live account was used for mutations.
Five trials per page type cover initial baseline, unchanged, addition, edit and
removal, comparing full and incremental output. All **100 acquisition assertions
passed**, with **zero focus changes**. These are direct extension-worker calls,
not subprocess CLI timings; keep them separate from the live table above.

| Page | Scenario | Full median ms | Changes median ms | Full tokens | Changes tokens |
|---|---|---:|---:|---:|---:|
| generic | initial | 13.7 | 14.1 | 2088 | 3891 |
| generic | unchanged | 5.4 | 4.1 | 2088 | 46 |
| generic | addition | 4.8 | 10.9 | 2093 | 149 |
| generic | edit | 5.5 | 5.4 | 2093 | 104 |
| generic | removal | 9.0 | 5.5 | 2088 | 117 |
| linkedin_fixture | initial | 6.7 | 5.0 | 130 | 364 |
| linkedin_fixture | unchanged | 1.8 | 1.8 | 130 | 45 |
| linkedin_fixture | addition | 2.1 | 1.5 | 135 | 158 |
| linkedin_fixture | edit | 2.2 | 1.8 | 135 | 107 |
| linkedin_fixture | removal | 2.1 | 1.6 | 130 | 126 |

Small pages and cold resets can cost **more** tokens because record IDs and
metadata outweigh removed boilerplate. Incremental mode does not avoid reading
the DOM. Large generic initial-snapshot timings varied under concurrent workstation
load; final-source raw trial data and DOM-only samples are retained. [Fixture chart](results/fixtures.png).

The fixture benchmark applies additions/edits/removals to a local record map and
checks known synthetic mutations. More detailed regression tests separately cover
exact message sender/direction/date/time and Unicode/whitespace, ordered movement,
shared-post/reaction exclusions, duplicate IDs, shadow trees, frames, actors,
missing responses and failures. Neither fixed reference assertions nor synthetic
fixtures establish semantic correctness on every unseen site or inbox.

## Verification and remaining limits

Final suite: **283 passed in 29.93 seconds, zero skips**. Python compilation,
JavaScript and shell syntax checks, and `git diff --check` passed. Additional
direct engine checks verify byte-budget eviction, oversized-baseline rejection
and pending-call limits. These measurements describe the PR candidate; no release was published.

- Full reads retain the original path and response fields. Existing Chrome and
  Hermes suites pass; an old worker/host silently ignoring changes mode is rejected.
- URL navigation, page reload, scope changes, stale/missing versions, lost responses,
  simulated worker-memory loss, eviction/expiry and actual browser-process restart
  recover through resets without synthetic removals. The browser restart reuses
  a persistent profile and verifies that the extension retained no baseline.
- The headless build's in-place extension reload API/UI was unavailable after three
  harness attempts, so the automated suite uses a physical browser-process restart.
  The installed extension's in-place handoff was subsequently verified after the other
  session paused. An independently created tab returned `no_changes`
  before Chrome's extension Reload control was used; its old baseline then returned
  `reset`, a new baseline ID, version 1, and zero removals. The next read returned
  `no_changes`. Separate before/after active-tab assertions passed during background
  reads. Chrome settings setup used the foreground and is excluded from read-focus
  measurements. Evidence: [installed-restart.json](results/installed-restart.json).
  No messages or invitations were sent.
- Independent pre-PR review found and reproduced nested loading indicators being
  consumed as message edits. The final source validates the consumed subtree; four
  new negative/recovery cases passed, independently rechecked by the reviewer.
- Permission failure at the injection boundary is simulated; loading/hidden/empty/
  oversized/invalid-selector failures are exercised in the actual extension. A
  failed read never advances state or invents removals.
- The observed live LinkedIn DOM lacked explicit self/other markers. Direction is
  **unknown** there; it is not silently labeled incoming. Explicit direction and
  continued-group metadata are verified on representative fixtures. Relative
  dates remain exact strings; no invented calendar dates/time zones are attached.
- Removals mean no longer observed in the rendered scope, including virtualized
  content. Site-side deletion is not established. Silent, unmarked application
  loading cannot be universally recognized. Empty scopes fail conservatively.
- Hermes full support remains. Incremental host implementation is outside this
  checkout; capability gating is tested, live Hermes incremental use is unverified.

The first live run failed 10 of 15 incremental assertions: the benchmark initially
ignored structured time fields and the extractor allowed CSS to uppercase original
date strings. The benchmark now reconstructs fields correctly; the extractor
preserves original rendered DOM text without CSS transforms. The exact dates,
avatar-versus-sender selection and transformed message text have dedicated tests.
[Failed-run aggregates](results/live-attempt1-failed-summary.json) remain visible.

Source revision, file hashes, environment and check evidence are in
[verification.json](results/verification.json). [Live raw metrics](results/live.json)
and [fixture raw metrics](results/fixtures.json) contain no private message text.
[Usage and rollback](../CHANGES_READS.md): omit `mode` or set `mode: "full"` to
revert behavior immediately; no persistent data migration is involved.


## Final acceptance matrix

| Frozen criterion | Result | Evidence / limit |
|---|---|---|
| Existing full-read behavior | Passing, integrated | Original branch retained; response shape and existing Chrome/Hermes suites |
| Generic changes and stable IDs | Passing, integrated | Adds/edits/removals, ordering, fallback/duplicate IDs; generic fixture trials |
| Tab/URL/actor/scope isolation | Passing, integrated | Concurrent actor and tab tests; explicit scope keys; URL reset tests |
| Versions and missed updates | Passing, integrated | No-change versions stable; stale/missing baseline and lost-response reset tests |
| Navigation, page reload, worker restart | Passing, integrated | Page lifecycle, memory loss, physical browser-process restart and installed extension in-place reload |
| Failed/permission/loading reads | Passing, integrated + simulated denial | Negative paths retain baseline; injection denial is simulated, not a changed live permission |
| Exact LinkedIn fields / false replies | Passing on fixtures; live scope limited | Exact raw text, sender, date/time, grouped metadata; ambiguous live direction stays unknown |
| Background focus | Passing, integrated + live | Input focus retained in fixtures; 30 live reads with zero focus changes |
| Bounded memory, no persistent page text | Passing, engine + static | TTL/entry limits, byte/pending negative checks; memory-only digests |
| Five-trial measurement | Passing, local + live | 100 fixture checks and 30 live reads; raw metrics/charts; model cost/time unmeasured |
| Hermes retained | Passing for full/client contract | Capability gate and existing suite; incremental host wiring is external/unverified |
