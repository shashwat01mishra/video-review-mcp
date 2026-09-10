"""
Run one video through both schemas and write both outputs to disk.

No MCP involved — this is just a Gemini call. Use it to see what the two
formats actually look like on your own content before deciding anything.

    python compare.py "https://www.youtube.com/watch?v=..."
    python compare.py /path/to/lecture.mp4
    python compare.py /path/to/demo.mp4 --high-motion
    python compare.py /path/to/demo.mp4 --schemas records_v2

Writes out_<schema>.md / .yaml next to wherever you run it, one file per
schema run. With no --schemas, every schema in SCHEMAS runs.
"""

import argparse
import sys

from dotenv import load_dotenv
from google.genai import types

# reuse the source-handling and client setup already written for the server
from server import GEMINI_MODEL, _build_video_part, client
import yaml

from postprocess import check_anchors, dump, normalise, parse_stream
from schemas import SCHEMA_DOC_TO_RECORDS, SCHEMAS

load_dotenv()


def out_path(schema: str) -> str:
    """Document schemas produce markdown; record schemas produce YAML streams."""
    ext = ".md" if schema.startswith("document") else ".yaml"
    return f"out_{schema}{ext}"


def convert(document_text: str) -> str:
    """Stage two: document -> records. Text only, so no video is re-uploaded.

    Cheap enough to iterate on repeatedly, which is the point: tuning record
    shape no longer costs a video call.
    """
    prompt = SCHEMA_DOC_TO_RECORDS.format(document=document_text)
    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=types.Content(parts=[types.Part(text=prompt)]),
    )
    return response.text


def conversion_loss(doc_text: str, rec_text: str) -> list:
    """Anchors present in the document but absent from the derived records.

    The only question stage two can be judged on: did restructuring drop
    anything the document already had.
    """
    lost = []
    for (name, d_got, want, _), (_, r_got, _, r_missing) in zip(
            check_anchors(doc_text), check_anchors(rec_text)):
        if d_got > r_got:
            lost.append((name, d_got, r_got, r_missing))
    return lost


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
    parser.add_argument("source", nargs="?",
                        help="local path, YouTube URL, or public video URL")
    parser.add_argument(
        "--convert",
        metavar="DOC",
        help="skip the video: convert an existing document output into records",
    )
    parser.add_argument(
        "--high-motion",
        action="store_true",
        help="denser frame sampling; use for fast-cut content, not lectures",
    )
    parser.add_argument(
        "--schemas",
        nargs="+",
        choices=list(SCHEMAS),
        default=list(SCHEMAS),
        help="which schemas to run (default: all)",
    )
    args = parser.parse_args()

    if args.convert:
        doc = open(args.convert, encoding="utf-8").read()
        print(f"[convert] {args.convert} -> records, text-only call")
        text = convert(doc)

        raw_path = "out_records_converted.raw.yaml"
        with open(raw_path, "w", encoding="utf-8") as f:
            f.write(text)
        try:
            units = parse_stream(text)
        except yaml.YAMLError as exc:
            print(f"[convert] INVALID YAML, raw kept at {raw_path}: {exc}", file=sys.stderr)
            raise SystemExit(1)

        units, n_merged = normalise(units)
        out = dump(units)
        path = "out_records_converted.yaml"
        with open(path, "w", encoding="utf-8") as f:
            f.write(out)
        print(f"[convert] {len(units)} units after merging {n_merged} duplicates -> {path}")

        for name, got, want, missing in check_anchors(out):
            mark = "OK  " if got == want else "MISS"
            print(f"    {mark} {name:18} {got}/{want}"
                  + (f"  missing: {missing}" if missing else ""))

        lost = conversion_loss(doc, out)
        if lost:
            print()
            print("  CONVERSION LOST content the document had:")
            for name, d_got, r_got, missing in lost:
                print(f"    {name}: document {d_got}, records {r_got}, missing {missing}")
        else:
            print()
            print("  conversion lost nothing the document had")
        return

    if not args.source:
        parser.error("a video source is required unless --convert is given")

    for schema in args.schemas:
        print(f"[{schema}] calling Gemini...", flush=True)
        try:
            text = run(args.source, schema, args.high_motion)
        except Exception as exc:
            print(f"[{schema}] FAILED: {exc}", file=sys.stderr)
            continue

        path = out_path(schema)

        if schema.startswith("records"):
            # keep the model's raw output: pass 2 is told to emit duplicates,
            # and the duplicate count is evidence about whether it obeyed.
            raw_path = path[: -len(".yaml")] + ".raw.yaml"
            with open(raw_path, "w", encoding="utf-8") as f:
                f.write(text)
            try:
                units = parse_stream(text)
            except yaml.YAMLError as exc:
                print(f"[{schema}] INVALID YAML, raw kept at {raw_path}: {exc}",
                      file=sys.stderr)
                continue
            units, n_merged = normalise(units)
            text = dump(units)
            print(f"[{schema}] {len(units)} units after merging {n_merged} duplicates")

        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"[{schema}] wrote {path} ({len(text)} chars)")

        for name, got, want, missing in check_anchors(text):
            mark = "OK  " if got == want else "MISS"
            print(f"    {mark} {name:18} {got}/{want}"
                  + (f"  missing: {missing}" if missing else ""))

    print("\nNow read the outputs. The question is not which reads nicer")
    print("top to bottom — the document will win that. Take one unit")
    print("from the middle of each, alone, and ask if it still means anything.")


if __name__ == "__main__":
    main()
