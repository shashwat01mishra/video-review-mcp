# video-review-mcp

An MCP server that feeds a video (local file, YouTube URL, or generic public
URL) to Gemini's native video understanding and returns notes built for a
model to read — not a summary a human skims.

Two tools, run in sequence:

```
review_video(source, high_motion, focus)  ->  a reference document   (expensive, run once)
convert_to_records(document)              ->  YAML retrieval units   (cheap, re-run freely)
```

## The files

```
schemas.py      the product      — the prompts. This is the actual work.
server.py       the delivery     — MCP plumbing; two tools, no schema switch.
postprocess.py  the cleanup      — parse, dedupe, sort, renumber, check anchors.
compare.py      the experiment   — runs schemas against a video, no MCP.
```

## Why two tools instead of one

The obvious design is one tool with a `schema` argument. It was built that
way first, and the argument was removed.

A single call that produced records directly meant every attempt at a better
record format cost a video call. Those calls are the expensive, slow, and by
far the noisiest part of the system. Splitting the stages means the video is
watched once and the record format can be re-derived from the resulting text
as often as you like, for a fraction of the cost.

**Do not re-merge them into a `schema="pipeline"` option.** That reintroduces
exactly the cost the split exists to remove.

## What the experiment actually found

The original open question was which of two schemas to ship: `document`,
which reads well whole, or `records`, whose units survive being retrieved
alone. The answer turned out to be neither, and the reasoning is worth more
than the conclusion.

**Record units read better alone than document rows do.** A row from the
document timeline reads `Resources represent data or state entities (e.g.
text documents, database rows, images)` — read alone, *resources of what?*
Nothing in the row says MCP. The corresponding unit says `Resources in Model
Context Protocol (MCP) represent...`. That difference is structural and
follows directly from the no-pronouns and context-line rules.

**But that advantage did not show up in the first actual retrieval test, and
it is not currently evidence of anything.** See the retrieval test section
below. The difference above is an observation about reading, made by the same
person who wrote the schema; it is not a measurement, and the README used to
call it "the one result that held up," which overstated it.

**But asking Gemini for records directly is unstable.** Four record-shaped
prompt variants, same seven-minute video, produced **8, 19, 28 and 13 units**.
The four labels on the architecture diagram — the highest-value content in
the whole video, because they exist only on screen and a transcript could
never recover them — appeared in **one of those four runs**. The document
schema captured all four.

The likely mechanism: prose has no cardinality. `<visual_notes>` is written
until it is done. Records force N discrete decisions — is this a unit, does
it clear the bar, was it already covered — each one a coin flip with an
invisible bias. Enumeration is where the variance lives, and no wording fixes
that, because it is inherent to asking a sampling process for enumerated
output.

**So the enumeration moved off the video call.** `review_video` writes prose.
`convert_to_records` turns that prose into units in a second, text-only call.
The result has the document's coverage (4/4 on the diagram labels) and the
records' isolation, which neither schema reached alone.

This does not abandon the original premise that boundaries should be set by
the system that watched the video. The document's timeline is already one
claim per row, and those rows were written while watching. The conversion
inherits those boundaries and adds self-containment; it never re-cuts them
with a similarity metric.

It also dissolves the channel problem. Asking a model per-unit whether
something was on screen produced `true` on 12 of 13 units — near useless, and
not because the model was lazy: in a slide deck nearly everything *is* on
screen. The informative quantity was always on-screen-**and-not**-spoken. In
the pipeline that is a lookup rather than a judgement: the timeline carries
its own channel column, and anything under `<visual_notes>` is screen-only by
construction of the section.

## The retrieval test, and why it proved nothing yet

`evaluate.py` asks twelve questions with deterministic substring grading, four
of them answerable only from on-screen content. It measures two things
separately: **coverage** (is the answer anywhere in this corpus) and
**retrieval** (does a top-k lookup surface it). Results on the reference
video:

| budget      | document | records |
| ----------- | -------- | ------- |
| top-3       | 12/12    | 12/12   |
| top-1       | 11/12    | 11/12   |
| 300 chars   | 11/12    | 11/12   |
| 900 chars   | 12/12    | 11/12   |

No advantage to records at any budget, and the document wins at the largest
one. Their failures do not even overlap — the document misses the diagram
labels, records misses the multi-tool example.

**Do not read that as records losing.** The test cannot detect the property
records were built for, for two structural reasons:

1. **The question supplies the missing context.** The case against the
   document row was that nothing in it says MCP. But the query is "What do
   Resources represent *in MCP*?" — the disambiguation the chunk lacks arrives
   with the question. In question-answering, the chunk never actually stands
   alone.

2. **The corpus is one video.** `Resources` cannot collide with anything
   because there is nothing else in the corpus. Self-containment exists to
   prevent *cross-source* confusion, and a single-source corpus structurally
   cannot exhibit that failure.

The discriminating experiment is a **second video from a vocabulary-sharing
domain** — Kubernetes, REST API design, anything using *Resources*, *Client*,
*Server*, *Context*. Then the document chunk that never says MCP has real
competition and the record unit that names MCP in every statement does not.
Two calls. Until someone runs it, the isolation claim is untested rather than
supported.

## Free-tier quotas, which bind harder than anything else here

Measured 2026-09-10 on the free tier:

- **`generate_content`: 20 requests per day, per model.** This is the real
  constraint on the project. A full `--answer` evaluation needs 24 and
  therefore cannot complete in one day.
- **`embed_content`: 100 items per minute.** One evaluation run embeds ~63.

Both caches (`.embed_cache.json`, `.answer_cache.json`) exist because of
those numbers, not for speed. Embeddings cached means varying top-k is free.
Answers cached means a run that dies at call 20 keeps its 20 and resumes
tomorrow instead of restarting.

A per-day quota does not recover by waiting, so `evaluate.py` raises
`DailyQuotaExhausted` immediately on it rather than retrying, and reports the
retrieval numbers regardless — those come from cached embeddings and are
unaffected.

Budget generation calls deliberately. Roughly a dozen went on prompt
iterations here before anyone noticed there were only twenty.

## What did not survive, and should not be re-derived

Recorded so nobody repeats these at five video calls apiece:

- **Most single-run causal claims did not hold.** Unit counts moved
  8 -> 19 -> 28 -> 13 across prompt variants. That spread is larger than any
  effect claimed from comparing two runs. One change is better supported than
  the rest: the prompt said `no preamble, no summary, no conclusion`, meant as
  a formatting rule, and the model applied it to *content* — dropping the
  video's closing analogy. Removing that phrasing made the missing item
  appear, as predicted in advance. Prediction plus mechanism, still n=1.

- **The document schema's stability is a prediction, not a measurement.** It
  ran successfully exactly once. The cardinality argument above is a reason to
  expect stability, not evidence of it. Measuring it is now cheap, and nobody
  has done it.

- **Anchors are a regression check, never a ranking metric.** `postprocess.py`
  holds a list of items known to be in the reference video. It exists to catch
  content vanishing silently — it caught a run that traded the diagram labels
  for a closing screen while the unit count went *up*. Using it to pick a
  winner quietly turns coverage into the objective, and coverage is not why
  this format was chosen. Isolation is.

- **Unit counts hide swaps.** Validate on set membership, not cardinality.

## Design choices worth knowing before you touch the code

**Legacy `generate_content`, not the Interactions API.** `generate_content`
exposes `video_metadata` (frame-rate and clip control on the video input),
which is the knob `high_motion` uses to fight Gemini's default ~1fps sampling
on fast-cut content. Confirm whether the Interactions API has since gained
that field before migrating; if it has, it is a straightforward swap in
`_build_video_part`.

**Three source paths, not one.** Gemini accepts a direct `file_uri` reference
only for YouTube URLs. Everything else — local files, arbitrary public URLs —
goes through the Files API: upload the bytes, poll until state is `ACTIVE`,
then reference the resulting URI. Generic URLs are streamed to a tempfile
first. That asymmetry is an API constraint, not a design choice.

**The docstrings on the tools are the interface, not documentation.** They are
sent verbatim to the calling model, which reads them to decide which tool to
call and with what. `review_video`'s docstring tells the model to pass its
output to `convert_to_records` rather than calling `review_video` twice.
Editing that text changes behaviour.

**`high_motion` instead of `fps`.** The caller — often a model — knows "this
is a fast-cut screen recording" and does not know what frame rate that
implies. Domain knowledge lives in the server; the interface exposes intent.

**The server returns text and writes nothing.** Whatever calls the tools
writes files with its own tools. Kills an entire category of work — file
transfer, path negotiation, permissions.

**Never discard a paid-for response.** Gemini wraps record output in a
markdown code fence often enough to matter, so `parse_stream` tolerates
fences; if parsing fails for any other reason, both the CLI and the tool
return the raw text with an explanation rather than raising. `compare.py`
also writes `out_*.raw.yaml` next to the cleaned output. This has already
paid for itself once.

**`records` and `records_v2` are dead but kept.** They stay in `schemas.py`
as the experimental record — the reasoning in their comments is the point —
but neither tool can select them.

## Known gap

Near-duplicate units survive. The conversion emits both *"The presenter is
Smitha Kolan, Senior AI Engineer at Google"* and *"The presenter name and
title shown on the lower third is ..."*; dedupe is exact-match after
normalisation, so differently-worded pairs both survive. They then embed
near-identically and consume two slots in a context window.

The obvious fix — cosine dedupe at a high threshold, drop the shorter — is
wrong as stated, and the reference output shows why. `u27` says Prompts are
*"reusable templates designed to guide model behavior"*; `u28` says they are
*"parameterized prompt templates managed on the server side"*. Those embed
near-identically and are **not** the same fact. Dropping the shorter deletes
"managed on the server side" permanently.

So high-similarity pairs here are of two kinds: true restatements, and
distinct facts about one subject that happen to share almost all their
wording. Cosine tells them apart not at all. Any dedupe worth building has to
merge the pair, or keep both — never silently drop one.

Not built, because it adds an embedding dependency and a per-unit API cost for
a problem invisible at 38 units. It compounds across a corpus, so build it
before this is pointed at one — and build it as a merge, not a drop.

## Verification status

Verified 2026-09-10 against live Gemini calls, Python 3.12, `mcp` 2.2.0,
`google-genai` 2.22.0, `PyYAML` 6.0.3:

- The YouTube source path works end to end.
- `gemini-3.7-flash` is a real model. A 503 on a first attempt is capacity,
  not a bad name; retry it.
- Both tools register with correct parameters; `review_video` takes `source`
  required plus two optional, `convert_to_records` takes `document`.
- `postprocess.py` round-trips real output: fence stripping, dedupe, sort,
  renumbering, anchor reporting.

**Not verified:** local-file and generic-URL source paths have never been run
against the live API — only YouTube has. `high_motion` has never been
exercised. The systemd unit has not been deployed.

## Setup

```bash
cd video-review-mcp
python -m venv venv
venv/Scripts/pip install -r requirements.txt    # venv/bin/pip on Linux
cp .env.example .env
# edit .env: paste your key from https://aistudio.google.com/apikey
```

`.env.example` is committed and must never hold a real key. `.env` is
gitignored and is where the key goes.

## Running the experiment

```bash
# stage one, from the video
venv/Scripts/python compare.py "https://www.youtube.com/watch?v=..." --schemas document

# stage two, text only
venv/Scripts/python compare.py --convert out_document.md

# regression check on any output, no API call
venv/Scripts/python postprocess.py out_records_converted.yaml --check
```

`--convert` costs a text-only call, so iterating on record shape is cheap.
Outputs land in `out_*.md` / `out_*.yaml` and are gitignored.

Judge the result by pulling a unit from the middle and reading it with
nothing around it. Not by which reads nicer top to bottom — the document
wins that, and it is not the question.

## Deploying on archdell

```bash
# edit video-review-mcp.service: replace CHANGE_ME with your user/home
sudo cp video-review-mcp.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now video-review-mcp.service
sudo systemctl status video-review-mcp.service
```

Since archdell is on the Tailscale mesh, the server is reachable from any
device on the mesh once running — no Funnel or public exposure needed.

## Connecting it to Claude

The streamable-http transport serves at **`/mcp`**, so the connector URL is
`http://<tailscale-ip>:8765/mcp` — not the bare host:port. That trailing path
is the most common reason a connector silently fails to handshake.

DNS-rebinding protection is off by default here (the SDK disables it when no
`transport_security` settings are passed), so a non-localhost `Host` header
works without extra config. If you ever pass `TransportSecuritySettings`, add
the Tailscale host to `allowed_hosts` or the connection is rejected.

Exact steps for adding a custom connector differ per Claude surface and that
UI shifts often — check the current docs for "add custom MCP connector."
