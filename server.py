"""
video-review-mcp
=================
An MCP server exposing two tools that run in sequence:

    review_video(source, ...)     -> a structured reference document
    convert_to_records(document)  -> self-contained YAML units for retrieval

They are deliberately NOT one tool. The video call is expensive and its
output varies run to run; the conversion is a cheap text-only call. Folding
them into a single tool would re-run the video call on every conversion,
which is exactly the cost the split exists to avoid. See schemas.py for how
that conclusion was reached.

`records` and `records_v2` remain in schemas.py as the experimental record
but are not reachable from either tool: they lost to the pipeline on every
measure taken, and nobody should be able to select them by accident.

Run standalone for local testing:
    python server.py

Deploy as a persistent service (see video-review-mcp.service) and connect
to it as a remote MCP connector over Tailscale. Note the endpoint path:
the streamable-http transport serves at /mcp, so the connector URL is
http://<host>:<port>/mcp — not the bare host:port.
"""

import os
import re
import tempfile
import time
from pathlib import Path

import requests
from dotenv import load_dotenv
from google import genai
from google.genai import types
from mcp.server import MCPServer
import yaml

from postprocess import dump, normalise, parse_stream
from schemas import SCHEMA_DOC_TO_RECORDS, SCHEMA_DOCUMENT

load_dotenv()

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
# NOTE: model names on Gemini's side move fast. Check
# https://ai.google.dev/gemini-api/docs/video-understanding for the current
# recommended model before assuming this default still holds. This one is
# NOT verified against the live API — no key was available at build time.
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.7-flash")
MCP_HOST = os.environ.get("MCP_HOST", "0.0.0.0")
MCP_PORT = int(os.environ.get("MCP_PORT", "8765"))

client = genai.Client(api_key=GEMINI_API_KEY)
mcp = MCPServer("video-review")

YOUTUBE_RE = re.compile(r"(youtube\.com/watch\?v=|youtu\.be/)")


def _is_youtube_url(source: str) -> bool:
    return bool(YOUTUBE_RE.search(source))


def _is_url(source: str) -> bool:
    return source.startswith("http://") or source.startswith("https://")


def _upload_and_wait(path: str):
    """Upload a local file via the Files API and block until it's ACTIVE."""
    uploaded = client.files.upload(file=path)
    while uploaded.state.name == "PROCESSING":
        time.sleep(2)
        uploaded = client.files.get(name=uploaded.name)
    if uploaded.state.name != "ACTIVE":
        raise RuntimeError(f"Gemini file upload failed: state={uploaded.state.name}")
    return uploaded


def _download_to_tempfile(url: str) -> str:
    """For non-YouTube URLs: Gemini only accepts YouTube URLs directly, so
    anything else has to be fetched and uploaded via the Files API instead."""
    resp = requests.get(url, stream=True, timeout=60)
    resp.raise_for_status()
    suffix = Path(url.split("?")[0]).suffix or ".mp4"
    fd, tmp_path = tempfile.mkstemp(suffix=suffix)
    with os.fdopen(fd, "wb") as f:
        for chunk in resp.iter_content(chunk_size=1 << 20):
            f.write(chunk)
    return tmp_path


def _build_video_part(source: str, high_motion: bool):
    """Resolve `source` into a Gemini content Part, handling local files,
    YouTube URLs, and generic public URLs differently since only YouTube
    gets a direct file_uri reference — everything else needs to actually
    reach the bytes."""
    # VideoMetadata's real fields on google-genai are start_offset, end_offset
    # and fps (verified against the installed SDK). Only fps is used here;
    # the offsets are the hook if you ever want to review a clip range.
    video_metadata = types.VideoMetadata(fps=5) if high_motion else None

    if _is_youtube_url(source):
        return types.Part(
            file_data=types.FileData(file_uri=source),
            video_metadata=video_metadata,
        )

    if _is_url(source):
        tmp_path = _download_to_tempfile(source)
        try:
            uploaded = _upload_and_wait(tmp_path)
        finally:
            os.remove(tmp_path)
        return types.Part(
            file_data=types.FileData(file_uri=uploaded.uri, mime_type=uploaded.mime_type),
            video_metadata=video_metadata,
        )

    # local file path
    uploaded = _upload_and_wait(source)
    return types.Part(
        file_data=types.FileData(file_uri=uploaded.uri, mime_type=uploaded.mime_type),
        video_metadata=video_metadata,
    )


@mcp.tool()
def review_video(
    source: str,
    high_motion: bool = False,
    focus: str = "",
) -> str:
    """Analyze a video using Gemini's native video understanding and return a
    structured reference document.

    This is the expensive call — it uploads or streams the video. Run it once
    per video. To turn the result into retrievable chunks, pass the returned
    document to `convert_to_records`; do NOT call this tool again for that.

    The returned document contains a summary, a timestamped table of claims
    with a channel column marking what was spoken versus shown on screen,
    notes on screen-only content, notes on the narration, and open questions.

    Args:
        source: Local filesystem path, a YouTube URL, or a direct public
            video URL.
        high_motion: Set True for fast-cut/high-motion content (UI demos,
            edited clips) to request denser frame sampling than Gemini's
            ~1fps default. Leave False for lectures/talks/slow content.
        focus: Optional free-text hint on what to pay extra attention to,
            e.g. "extract every formula shown on screen". Leave blank for a
            general-purpose review.
    """
    video_part = _build_video_part(source, high_motion)
    focus_line = f"\nAdditional focus for this review: {focus}\n" if focus else ""
    prompt = SCHEMA_DOCUMENT.format(focus_line=focus_line)

    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=types.Content(parts=[video_part, types.Part(text=prompt)]),
    )
    return response.text


@mcp.tool()
def convert_to_records(document: str) -> str:
    """Convert a document from `review_video` into self-contained knowledge
    units for a retrieval system, as a stream of YAML documents separated by
    `---`.

    Each unit is written to be read ALONE: it names its own subject instead of
    using pronouns, and carries a `context` line that is deliberately
    redundant with its neighbours, because at retrieval time the neighbours
    are gone. Use this when the output will be embedded, chunked, or fetched a
    piece at a time. If the document is going to be read start to finish
    instead, it is already the better format and needs no conversion.

    No video is uploaded, so this is cheap relative to `review_video` and safe
    to re-run on the same document.

    Args:
        document: The full text returned by `review_video`. Pass it verbatim;
            the conversion reads its section headings and the channel column
            to decide what becomes a unit and which channel carried it.
    """
    prompt = SCHEMA_DOC_TO_RECORDS.format(document=document)
    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=types.Content(parts=[types.Part(text=prompt)]),
    )
    raw = response.text

    # Same guard as the CLI path: a paid-for response is never discarded.
    # Gemini wraps this output in a ```yaml fence often enough that
    # parse_stream tolerates it, but if it is unparseable for some other
    # reason the caller gets the raw text and an explanation, not an
    # exception and nothing.
    try:
        units = parse_stream(raw)
    except yaml.YAMLError as exc:
        return (
            f"# WARNING: this output did not parse as YAML ({exc}).\n"
            f"# Returned exactly as Gemini produced it: no duplicate merging,\n"
            f"# no timestamp sort, no id renumbering was applied.\n\n{raw}"
        )

    units, _ = normalise(units)
    return dump(units)


if __name__ == "__main__":
    mcp.run(transport="streamable-http", host=MCP_HOST, port=MCP_PORT)
