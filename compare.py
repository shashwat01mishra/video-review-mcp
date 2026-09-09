"""
Run one video through both schemas and write both outputs to disk.

No MCP involved — this is just a Gemini call. Use it to see what the two
formats actually look like on your own content before deciding anything.

    python compare.py "https://www.youtube.com/watch?v=..."
    python compare.py /path/to/lecture.mp4
    python compare.py /path/to/demo.mp4 --high-motion

Writes out_document.md and out_records.yaml next to wherever you run it.
"""

import argparse
import sys

from dotenv import load_dotenv
from google.genai import types

# reuse the source-handling and client setup already written for the server
from server import GEMINI_MODEL, _build_video_part, client
from schemas import SCHEMAS

load_dotenv()

OUT_FILES = {
    "document": "out_document.md",
    "records": "out_records.yaml",
}


def run(source: str, schema: str, high_motion: bool) -> str:
    video_part = _build_video_part(source, high_motion)
    prompt = SCHEMAS[schema].format(focus_line="")
    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=types.Content(parts=[video_part, types.Part(text=prompt)]),
    )
    return response.text


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="local path, YouTube URL, or public video URL")
    parser.add_argument(
        "--high-motion",
        action="store_true",
        help="denser frame sampling; use for fast-cut content, not lectures",
    )
    args = parser.parse_args()

    for schema in ("document", "records"):
        print(f"[{schema}] calling Gemini...", flush=True)
        try:
            text = run(args.source, schema, args.high_motion)
        except Exception as exc:
            print(f"[{schema}] FAILED: {exc}", file=sys.stderr)
            continue

        path = OUT_FILES[schema]
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"[{schema}] wrote {path} ({len(text)} chars)")

    print("\nNow read both. The question is not which reads nicer top to")
    print("bottom — the document will win that. Take one unit from the middle")
    print("of each, on its own, and ask whether it still means anything.")


if __name__ == "__main__":
    main()
