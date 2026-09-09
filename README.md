# video-review-mcp

MCP server, one tool: `review_video`. Feeds a video (local file, YouTube URL,
or generic public URL) to Gemini's native video understanding and returns a
structured markdown review — not a summary, a document built for a model to
read without re-inferring structure from prose.

## The three files

```
schemas.py   the product      — two prompts. This is the actual work.
server.py    the delivery     — plumbing that gets a video to Gemini.
compare.py   the experiment   — runs both schemas, no MCP.
```

`schemas.py` is imported, never run. `server.py` runs as a service.
`compare.py` runs once, manually — and it is what you should run first.

## Design choices worth knowing before you touch the code

**Two schemas, because the right one isn't known yet.** `document` produces a
readable reference doc; `records` produces a stream of self-contained YAML
units separated by `---`. The single structural difference: in `document`,
Gemini writes prose and a chunker cuts it later; in `records`, Gemini emits
the units directly, so the boundary decision is made by the system that
actually watched the video rather than by a similarity metric applied
afterward. Everything else in `records` — the redundant `context` line, the
no-pronouns rule, one-claim-per-unit — follows from the premise that each
unit will be read alone.

`document` reads better top to bottom. `records` survives retrieval. Run
both on one video and judge by pulling a unit from the middle of each and
reading it in isolation — not by which reads nicer whole.

**Legacy `generate_content` API, not the Interactions API.** `generate_content`
exposes `video_metadata` (frame-rate and clip control on the video input),
which is the knob `high_motion` uses to fight Gemini's default ~1fps
sampling on fast-cut content. Confirm whether the Interactions API has since
gained that field before migrating; if it has, it's a straightforward swap
in `_build_video_part`.

**Three source paths, not one.** Gemini accepts a direct `file_uri` reference
only for YouTube URLs. Everything else — local files, arbitrary public URLs
— goes through the Files API: upload the bytes, poll until the file's state
is `ACTIVE`, then reference the resulting URI. Generic URLs get streamed to
a tempfile first (Gemini can't fetch them itself), then follow the same
upload path as a local file. That asymmetry is an API constraint, not a
design choice, and it's what forces the dispatch in `_build_video_part`.

**The docstring on `review_video` is the interface, not documentation.** It's
sent verbatim to the calling model as the tool description — it's what the
model reads to decide whether to call the tool and with which arguments. The
`schema` parameter description is a decision procedure written for a model,
not an explanation written for a human. Editing that text changes the
model's behavior.

**`high_motion` instead of `fps`.** The caller — often a model — knows "this
is a fast-cut screen recording" and does not know what frame rate that
implies. Domain knowledge lives in the server; the interface exposes intent.

**The server returns text and writes nothing.** No disk writes on the server
side, no file sync back across Tailscale. Whatever calls the tool writes the
`.md` file locally with its own tools. Kills an entire category of work —
file transfer, path negotiation, permissions — and keeps the server
single-purpose.

## Verification status

Verified on 2026-09-09, Python 3.12, against the actually-installed packages
(`mcp` 2.2.0, `google-genai` 2.22.0):

- `mcp.server.MCPServer` is correct. `mcp.server.fastmcp.FastMCP` no longer
  exists — mcp 2.x renamed it. Anything written before Aug 2026 targets the
  old API and will not run.
- `MCPServer.run(transport="streamable-http", host=..., port=...)` forwards
  host/port correctly.
- `types.VideoMetadata` fields are `fps`, `start_offset`, `end_offset`.
- `types.FileData(file_uri=..., mime_type=...)` and `Part.video_metadata`
  are real.
- `review_video` registers with all four parameters, `source` required, the
  other three defaulted; the unknown-schema guard raises.
- Source routing (YouTube / generic URL / POSIX path / Windows path) is
  correct on representative inputs.

**Not verified:** every actual Gemini call, since no API key was available.
That includes the default model name `gemini-3.7-flash` — check
https://ai.google.dev/gemini-api/docs/video-understanding for the current
recommended model before trusting it.

## Setup

```bash
cd video-review-mcp
python -m venv venv
venv/Scripts/pip install -r requirements.txt    # venv/bin/pip on Linux
cp .env.example .env
# edit .env: paste your key from https://aistudio.google.com/apikey
```

Run the experiment before anything else — it needs no MCP, no systemd, no
connector config, just a key:

```bash
venv/Scripts/python compare.py "https://www.youtube.com/watch?v=..."
```

That writes `out_document.md` and `out_records.yaml`. Two Gemini calls.

Only once you know which schema you want does `server.py` matter.

```bash
venv/Scripts/python server.py    # should bind 0.0.0.0:8765 with no errors
```

## Deploying on archdell

```bash
# edit video-review-mcp.service: replace CHANGE_ME with your user/home
sudo cp video-review-mcp.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now video-review-mcp.service
sudo systemctl status video-review-mcp.service
```

Since archdell is on the Tailscale mesh, the server is reachable from any
device on the mesh once it's running — no Funnel or public exposure needed.

## Connecting it to Claude

The streamable-http transport serves at **`/mcp`**, so the connector URL is
`http://<tailscale-ip>:8765/mcp` — not the bare host:port. That trailing path
is the most common reason a connector silently fails to handshake.

DNS-rebinding protection is off by default in this configuration (the SDK
disables it when no `transport_security` settings are passed), so a
non-localhost `Host` header works without extra config. If you ever pass
`TransportSecuritySettings`, you must add the Tailscale host to
`allowed_hosts` or the connection will be rejected.

Exact steps for adding a custom connector differ per Claude surface
(Desktop, Code, claude.ai) and that UI shifts often — check the current docs
for "add custom MCP connector."
