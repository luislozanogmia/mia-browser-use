# Incremental page reads

## Acceptance contract (frozen before implementation)

Target: the Chrome extension in this repository; preserve full reads on Chrome
and Hermes Desktop. Base: fb2ebc9, branch play-live. Delivery is local source;
no commit, deployment, message sending, invitation, or release is authorized.

| Criterion | Initial state | Required evidence / recovery |
|---|---|---|
| Full reads retain response and behavior | unknown | existing suite plus route regression |
| Generic DOM additions, edits, removals, unchanged | missing | headless browser integration; stable DOM IDs and fallback IDs |
| Separate tab, exact URL, actor, selector and limit | missing | isolation and concurrent calls |
| Baseline IDs, versions, missed update detection | missing | stale/missing tokens cause explicit reset |
| Navigate, reload, worker restart, eviction recovery | missing | lifecycle and store reset tests |
| Failed, loading, permission-denied reads never remove content | missing | negative read paths; no state advancement |
| Exact LinkedIn message fields; previews/drafts/reactions not incoming | missing | synthetic DOM fixtures, no live writes |
| Background read leaves focus alone | unknown | two-page headless checks and Chrome API focus spies |
| Bounded memory, no persistent page text | missing | retention/TTL tests and source review |
| Five trials, same tokenizer, correctness and focus counts | missing | reproducible local benchmark, cold and warm costs separated |
| Hermes retained | unknown | existing suite; capability gate for changes mode |

Live LinkedIn acceptance and an actual Hermes host are separate from synthetic
fixtures and remain unverified unless explicitly recorded below.

## Architecture and scope

`ghost_read` defaults to its original full-text implementation, including its
numbered-element snapshot and existing spreadsheet handling. The changes branch
runs a separate, read-only DOM extractor in Chrome's isolated world, then compares
record hashes in the extension worker. It never activates, scrolls, navigates or
fetches page data. It does not use the spreadsheet export path, private site APIs,
or copied cookies. There is no new browser transport.

The comparison key includes tab, actor, selector and limit. Exact URL (including
query/fragment), document identity and scope are checked before reuse. Chrome
navigation/loading/close events invalidate all matching in-flight work and
baselines. Chrome's document ID and a document-local UUID protect against reloads
at the same URL. A worker restart intentionally loses all baselines.

Records prefer unique site message/event IDs or element IDs; text directly inside
a uniquely identified element uses that element and its child path. Other nodes
use WeakMap identities in the current document. Duplicate site IDs fall back to
node identity. Unidentified DOM replacement is an addition and removal, rather
than a guessed edit. Movement is reported through `positions`.

A removal means **no longer observed in the loaded DOM scope**, not a confirmed
server-side deletion. Virtualization, pagination, collapsed sections or scrolling
can unload content. This feature does not load older conversations or unseen
pages, and cannot establish a site's deletion semantics.

## Usage

Full read (unchanged; still the default):

```bash
./mia-browser-use call ghost_read --backend chrome --actor monitor-a \
  --args '{"tab_id":123,"max_chars":100000}'
```

Initial incremental read:

```bash
./mia-browser-use call ghost_read --backend chrome --actor monitor-a \
  --args '{"tab_id":123,"mode":"changes","max_chars":100000}'
```

The CLI wraps the result in `{ "backend": "chrome", "result": ... }`. Save the
returned `result.baseline_id` and `result.version`. Use the same actor, tab,
selector and limit on the next call:

```bash
./mia-browser-use call ghost_read --backend chrome --actor monitor-a \
  --args '{"tab_id":123,"mode":"changes","max_chars":100000,"baseline_id":"COPY_RETURNED_ID","version":1}'
```

An unchanged result is compact:

```json
{"mode":"changes","baseline_id":"...","from_version":1,"version":1,"status":"no_changes"}
```

A change has `status: "changes"`, the previous `from_version`, a new `version`,
`additions` (whole new records), `edits` (whole replacement records), and `removals`
(ID-only objects). `positions`, when present, contains `{id, after_id}` moves,
with `null` meaning first. The initial reset's additions are in document order.
Apply removals/additions/edits first, then positions in their returned order.
Changes IDs are observation identifiers, **not click choices**. Use a normal full
read or vacuum when numbered interactive elements are needed.

A reset has `status: "reset"`, a new baseline ID, `version: 1`,
`from_version: null`, `reset_reason`, all current records in `additions`, and no
removals. Replace the caller's entire local snapshot. Missing/stale tokens,
navigation, different scope, reload, restart, eviction or expiry require this
behavior. A dropped response cannot silently skip changes: the next stale version
causes a reset. Versions advance only when observations or their ordering change.

Use a distinct configured actor for each independent monitor. Concurrent reads
for the same scope serialize; different actors/tabs retain independent baselines.
If two clients deliberately share an actor and stale token, one may receive a
reset after the other advances the baseline. Never treat a failed call as an
acknowledgement or advance the caller's tokens after an error.

## Exact text, messaging, and error handling

Generic pages yield `kind: "text"` records without a guessed sender or direction.
The LinkedIn adapter recognizes actual message-body containers, including message
containers inside shadow trees and readable same-origin frames. It returns exact
source text from rendered text nodes, preserving Unicode, repeated spaces and
explicit line breaks. It does not trim, normalize, repair, apply CSS uppercase,
resolve relative dates, or invent time zones. Available sender/date/time strings
and a `time` element's `datetime` attribute are separate fields; missing fields
are null. Explicit continuation-group markers allow sender/time inheritance.

Direction is `incoming`, `outgoing`, or `unknown`. Only explicit self/other DOM
markers or an explicitly continued group establish direction. In the observed
live LinkedIn layout, such markers were absent, so direction remains unknown;
callers must not count these as confirmed incoming messages. A future site adapter
may establish direction with additional browser-visible evidence. No sender-name
heuristic is used.

Conversation previews such as `You: ...` remain generic text. Draft/editor values
are excluded. Reaction controls outside message bodies are never messages. Shared
post cards remain generic text. Visible controls inside a purported message body
raise `MESSAGE_AMBIGUOUS`, rather than becoming a reply.

Loading tab/document/frame state, visible busy/spinner markers, missing/invalid
selectors, denied injection permissions, hidden scopes, unreadable rendered
frames, empty reads and oversized reads are errors. They never become an empty
successful baseline or removals. On errors, retry only when the cause has been
resolved; narrow the selector for an unreadable frame or a legitimately busy
unrelated section. A completely empty scope is conservatively `READ_EMPTY` because
this reader cannot establish whether it is a real empty state. Browser-ready and
explicit loading markers are observable; arbitrary sites' unmarked asynchronous
loading cannot be universally distinguished from content changes.

## Retention and bounds

The worker retains only IDs, SHA-256 digests, URL/scope/document metadata and
versions, in memory. No baseline page/message text is written to storage, disk,
logs or the existing chat stores. Per-record digest work runs concurrently.

Limits: 64 baselines, a 2 MiB serialized metadata/ID/hash budget, 10-minute idle
expiry checked on subsequent reads, and 128 pending calls. A read is bounded to
2,000 records and 50,000 visited DOM nodes. Changes-mode `max_chars` (1–100,000,
default 4,000) bounds serialized observation characters, including metadata; it
is intentionally stricter than the legacy text-only limit. Oversized reads fail
without retaining a partial baseline. Narrow selectors or raise the limit.
Document-local node identity tables are WeakMaps, allowing detached nodes to be
collected. No persistent profile or database migration is introduced.

## Hermes compatibility

Full reads remain supported on both transports. Incremental requests require a
Hermes host advertising `read_changes_v1` in the status capability list. The host
must implement the same read contract; otherwise clients return
`UNSUPPORTED_CAPABILITY`. A response silently falling back to full mode is rejected
on both backends. The separately owned Hermes host was not changed or live-tested
here. This repository supplies the reusable JavaScript store/extractor and the
protocol/capability guard, not a deployed Hermes host implementation.

## Reproduction and rollback

```bash
python3 -m pip install -r requirements-dev.txt
python3 benchmarks/changes_reads.py --install-browser
python3 -m pytest -q
python3 benchmarks/changes_reads.py --fixtures
# Set BENCHMARK_REFERENCE to the directory containing run_mia.py and results.json.
# Select an existing background tab in your own Chrome session.
python3 benchmarks/changes_reads.py --live --tab-id 123 \
  --reference "$BENCHMARK_REFERENCE"
```

The browser driver is an optional **test harness**, not a production transport.
The repository transport-boundary test permits its imports only in the two named
test/benchmark files; all other boundary checks remain in place.

Rollback immediately by omitting `mode` or setting `"mode":"full"` and discarding
caller baseline IDs. Reloading the extension clears all memory-only baselines.
No cookies, profiles, message state, persistent capture files, scheduler or cloud
app needs reverting. The local unpacked extension was reloaded for live tests;
there is no published release, commit, push, or installer change.

Measured results and the final acceptance evidence are in
[benchmarks/REPORT.md](benchmarks/REPORT.md). Metrics files and charts contain no
private message text. Historical private captures remain in their original location
and were not copied into this repository.


Final validation: **283 tests passed**, with zero skips. A real browser-process
restart verifies extension baseline loss/recovery. The installed in-place
extension reload also passed: stale baseline → reset/new ID/version 1, zero
removals → no changes on the next read. Background read focus assertions passed;
Chrome settings setup used the foreground. See the acceptance matrix and
`benchmarks/results/installed-restart.json` for exact scope.
