"""
video-review-mcp
=================
An MCP server exposing one tool, `review_video`, that hands a video (local
file, YouTube URL, or generic public URL) to Gemini's native video
understanding and returns structured notes.

Two output schemas, selected per call — see schemas.py for the reasoning:
    "document"  a readable reference doc; best read whole
    "records"   self-contained YAML units; best chunked and retrieved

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

from schemas import SCHEMAS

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
    schema: str = "document",
    high_motion: bool = False,
    focus: str = "",
) -> str:
    """Analyze a video using Gemini's native video understanding and return
    structured notes.

    Args:
        source: Local filesystem path, a YouTube URL, or a direct public
            video URL.
        schema: "document" (default) returns a readable reference document —
            summary, timestamped claim table, visual/spoken notes. Best when
            the whole thing will be read at once. "records" returns a stream
            of self-contained YAML units separated by `---`, each readable
            alone. Best when the output will be chunked and retrieved.
        high_motion: Set True for fast-cut/high-motion content (UI demos,
            edited clips) to request denser frame sampling than Gemini's
            ~1fps default. Leave False for lectures/talks/slow content.
        focus: Optional free-text hint on what to pay extra attention to,
            e.g. "extract every formula shown on screen". Leave blank for a
            general-purpose review.
    """
    if schema not in SCHEMAS:
        raise ValueError(
            f"unknown schema {schema!r}; expected one of {sorted(SCHEMAS)}"
        )

    video_part = _build_video_part(source, high_motion)
    focus_line = f"\nAdditional focus for this review: {focus}\n" if focus else ""
    prompt = SCHEMAS[schema].format(focus_line=focus_line)

    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=types.Content(parts=[video_part, types.Part(text=prompt)]),
    )
    return response.text


if __name__ == "__main__":
    mcp.run(transport="streamable-http", host=MCP_HOST, port=MCP_PORT)
