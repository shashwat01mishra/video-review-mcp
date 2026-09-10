"""
Normalise a `records` YAML stream: dedupe, merge channel flags, sort, renumber.

The schema deliberately asks Gemini for DUPLICATES. Pass 2 re-emits every
on-screen artifact without checking whether pass 1 already covered it,
because "skip what you already wrote" is a cross-reference constraint — the
same shape as the `relates_to` field that got dropped for being unreliable.
A duplicate is visible and mechanically removable; a silent omission is
neither. So the model is told to over-emit and the cleanup happens here.

Two things this fixes that the prompt could not:

  order   — pass 2 output lands after pass 1 output, so ids stopped tracking
            time. Sorting here makes id order a derived property instead of
            something the model has to maintain across passes.

  channel — `on_screen` and `spoken` are asked as two independent yes/no
            questions, never as one three-way choice. When the same statement
            arrives twice, its flags are OR-ed. "Both" is computed, not judged.

Usage:
    python postprocess.py out_records_v2.raw.yaml           # normalise to stdout
    python postprocess.py out_records_v2.yaml --check       # anchor report
"""

import argparse
import re
import sys

import yaml

# Items known to be in the reference video, each verified against an
# independent run of the `document` schema. Presence is checked directly:
# unit COUNTS hide swaps, where one real item is traded for another and the
# total does not move.
ANCHORS = {
    "diagram labels": ["Do ABC", "Fetch DECF", "Gen GHI", "Send JKL"],
    "http analogy": ["HTTP"],
    "presenter title": ["Smitha Kolan"],
    "four primitives": ["Tools", "Resources", "Prompts", "Context"],
    "closing screen": ["Build what"],
}


def strip_fences(text: str) -> str:
    """Drop a wrapping ```yaml ... ``` fence if the model added one.

    The prompt says not to wrap the output, and the model wraps it anyway
    often enough to matter. Cheaper to tolerate here than to keep escalating
    the instruction.
    """
    t = text.strip()
    if not t.startswith("```"):
        return text
    lines = t.splitlines()[1:]
    if lines and lines[-1].strip().startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines)


def parse_stream(text: str) -> list:
    """Parse a `---`-separated record stream into dicts. Raises yaml.YAMLError."""
    return [u for u in yaml.safe_load_all(strip_fences(text)) if u]


def to_seconds(ts: str) -> int:
    """'07:42' or '1:07:42' -> seconds. Unparseable sorts last."""
    try:
        parts = [int(p) for p in str(ts).strip().split(":")]
    except ValueError:
        return 10 ** 9
    total = 0
    for p in parts:
        total = total * 60 + p
    return total


def dedupe_key(unit: dict) -> str:
    """Statements matching after case/space/punctuation flattening are one unit."""
    text = str(unit.get("statement", ""))
    text = re.sub(r"\s+", " ", text.lower()).strip()
    return re.sub(r"[^a-z0-9 ]", "", text)


def normalise(units: list) -> tuple:
    """Merge duplicates, sort by timestamp, renumber ids. Returns (units, n_merged)."""
    merged = {}
    for unit in units:
        if not isinstance(unit, dict) or not unit.get("statement"):
            continue
        key = dedupe_key(unit)
        if key in merged:
            keep = merged[key]
            # a channel seen in either copy is a channel that carried it
            for flag in ("on_screen", "spoken"):
                keep[flag] = bool(keep.get(flag)) or bool(unit.get(flag))
            # earliest timestamp wins
            if to_seconds(unit.get("time", "")) < to_seconds(keep.get("time", "")):
                keep["time"] = unit["time"]
        else:
            merged[key] = dict(unit)

    out = sorted(merged.values(), key=lambda u: to_seconds(u.get("time", "")))
    for i, unit in enumerate(out, 1):
        unit["id"] = "u%02d" % i
    return out, len(units) - len(out)


def dump(units: list) -> str:
    """Re-emit as a `---`-separated stream with a stable field order."""
    order = ["id", "time", "on_screen", "spoken", "type", "context", "statement"]
    chunks = []
    for unit in units:
        body = {k: unit[k] for k in order if k in unit}
        body.update({k: v for k, v in unit.items() if k not in order})
        chunks.append(yaml.dump(body, sort_keys=False, allow_unicode=True,
                                default_flow_style=False, width=88).rstrip())
    return "---\n" + "\n---\n".join(chunks) + "\n"


def check_anchors(text: str) -> list:
    """Report which known-present items survived. Set membership, not counts."""
    rows = []
    for name, needles in ANCHORS.items():
        hits = [n for n in needles if n.lower() in text.lower()]
        rows.append((name, len(hits), len(needles), [n for n in needles if n not in hits]))
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("path")
    ap.add_argument("--check", action="store_true", help="anchor report instead of normalising")
    args = ap.parse_args()

    raw = open(args.path, encoding="utf-8").read()

    if args.check:
        print(f"{args.path}:")
        for name, got, want, missing in check_anchors(raw):
            mark = "OK  " if got == want else "MISS"
            note = f"  missing: {missing}" if missing else ""
            print(f"  {mark} {name:18} {got}/{want}{note}")
        return

    try:
        units = parse_stream(raw)
    except yaml.YAMLError as exc:
        print(f"INVALID YAML: {exc}", file=sys.stderr)
        raise SystemExit(1)

    units, n_merged = normalise(units)
    print(dump(units), end="")
    print(f"# {len(units)} units, {n_merged} duplicates merged", file=sys.stderr)


if __name__ == "__main__":
    main()
