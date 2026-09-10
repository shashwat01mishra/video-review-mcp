"""
Retrieval test: document chunks vs. converted records, same video, same questions.

The whole project rests on a claim that was never tested — that record units
survive retrieval and document chunks do not. That claim came from reading
units by eye, which is the same eye that wrote the schema. This measures it.

The design separates two things that get conflated in RAG evaluation:

    coverage   is the answer anywhere in this corpus at all?
    retrieval  does a top-k lookup actually surface it?

A format can lose either way, and the fixes are opposite: a coverage failure
means the extraction dropped content, a retrieval failure means the content is
there but the chunk carrying it does not look like the question. Only the
second one is what "survives retrieval" is about.

Answers are scored on required substrings, so grading is deterministic — no
model judges another model's output. Questions deliberately include several
whose answers exist ONLY in the visual channel, since that is the content the
whole pipeline exists to preserve.

    python evaluate.py                 # coverage + retrieval, embeddings only
    python evaluate.py --answer        # also generate answers from retrieved text

Chunking the document is done the way a RAG pipeline would actually do it —
fixed-size groups of lines — because "a chunker cuts it later" was the premise
records were meant to beat. Chunking it by its own section headings would be
testing a hand-built chunker, not the claim.
"""

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import types
from google.genai.errors import ClientError, ServerError

from postprocess import parse_stream

load_dotenv()

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
CACHE_PATH = Path(".embed_cache.json")
ANSWER_CACHE = Path(".answer_cache.json")
EMBED_MODEL = os.environ.get("GEMINI_EMBED_MODEL", "gemini-embedding-001")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.7-flash")
TOP_K = 3
DOC_CHUNK_CHARS = 500

# (question, required substrings in a correct answer, channel the answer lives in)
QUESTIONS = [
    ("What four capability labels are shown inside the MCP Server box in the "
     "communication loop diagram?",
     ["Do ABC", "Fetch DECF", "Gen GHI", "Send JKL"], "visual"),
    ("Who presents this video and what is their job title?",
     ["Smitha Kolan"], "visual"),
    ("What are the interaction arrows labelled in the MCP communication loop "
     "diagram?",
     ["Call tools"], "visual"),
    ("What metadata fields do MCP tools and resources expose?",
     ["escription", "nput"], "visual"),
    ("What are the four primitives that MCP defines?",
     ["Tools", "Resources", "Prompts", "Context"], "spoken"),
    ("What are Prompts in the Model Context Protocol?",
     ["templat"], "spoken"),
    ("What do Resources represent in MCP?",
     ["data"], "spoken"),
    ("Which web technology is MCP compared to for standardisation?",
     ["HTTP"], "spoken"),
    ("Why are traditional APIs a poor fit for language models?",
     ["determin"], "spoken"),
    ("What are the two components of the MCP architecture?",
     ["Client", "Server"], "spoken"),
    ("Does MCP replace REST or GraphQL APIs?",
     ["REST"], "spoken"),
    ("In the multi-tool assistant example, which three services are involved?",
     ["Calendar", "Notes", "Email"], "spoken"),
]


def chunk_document(text: str, target: int = DOC_CHUNK_CHARS) -> list:
    """Group consecutive lines into ~target-sized chunks.

    Deliberately naive. The document's design bet was that a chunker cuts it
    up afterwards; this is that chunker.
    """
    chunks, current = [], []
    size = 0
    for line in text.splitlines():
        if size + len(line) > target and current:
            chunks.append("\n".join(current))
            current, size = [], 0
        current.append(line)
        size += len(line) + 1
    if current:
        chunks.append("\n".join(current))
    return [c for c in chunks if c.strip()]


def chunk_records(text: str) -> list:
    """One chunk per unit. No chunker involved — that is the entire point."""
    out = []
    for unit in parse_stream(text):
        out.append("\n".join(f"{k}: {v}".strip() for k, v in unit.items()))
    return out


def _cache_key(text: str, task: str) -> str:
    return hashlib.sha256(f"{EMBED_MODEL}|{task}|{text}".encode()).hexdigest()


def _load_cache() -> dict:
    if CACHE_PATH.exists():
        try:
            return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def embed(texts: list, task: str) -> list:
    """Embed in batches, caching to disk. task is RETRIEVAL_DOCUMENT or _QUERY.

    The free tier allows 100 embedded items per minute and one full run of this
    test uses ~63, so a second run inside the same minute fails. Caching makes
    every re-run free, which matters because varying top-k is the whole point
    of having this script.
    """
    cache = _load_cache()
    missing = [t for t in texts if _cache_key(t, task) not in cache]

    for i in range(0, len(missing), 20):
        batch = missing[i:i + 20]
        for attempt in range(4):
            try:
                resp = client.models.embed_content(
                    model=EMBED_MODEL,
                    contents=batch,
                    config=types.EmbedContentConfig(task_type=task),
                )
                break
            except ClientError as exc:
                if "RESOURCE_EXHAUSTED" not in str(exc) or attempt == 3:
                    raise
                wait = 62
                print(f"  quota hit, waiting {wait}s (attempt {attempt + 1}/3)",
                      file=sys.stderr)
                time.sleep(wait)
        for text, e in zip(batch, resp.embeddings):
            cache[_cache_key(text, task)] = e.values
        CACHE_PATH.write_text(json.dumps(cache), encoding="utf-8")

    return [cache[_cache_key(t, task)] for t in texts]


def cosine(a: list, b: list) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


def contains_all(text: str, needles: list) -> bool:
    low = text.lower()
    return all(n.lower() in low for n in needles)


class DailyQuotaExhausted(RuntimeError):
    """The free tier allows 20 generate calls per day. Waiting will not help."""


def answer_from(context: str, question: str) -> str:
    """Answer using only the retrieved text, or say so when it is not enough.

    Cached on disk. The free tier allows 20 generate calls PER DAY, and a full
    --answer run needs 24, so a run will die partway. Caching means the calls
    already spent are kept and tomorrow's run resumes instead of restarting.
    """
    cache_key = hashlib.sha256(
        f"{GEMINI_MODEL}|{context}|{question}".encode()).hexdigest()
    cache = {}
    if ANSWER_CACHE.exists():
        try:
            cache = json.loads(ANSWER_CACHE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            cache = {}
    if cache_key in cache:
        return cache[cache_key]

    prompt = (
        "Answer the question using ONLY the notes below. Do not use outside "
        "knowledge. If the notes do not contain the answer, reply exactly "
        "INSUFFICIENT and nothing else.\n\n"
        f"NOTES:\n{context}\n\nQUESTION: {question}\n\nANSWER:"
    )
    for attempt in range(5):
        try:
            resp = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=types.Content(parts=[types.Part(text=prompt)]),
            )
            text = (resp.text or "").strip()
            cache[cache_key] = text
            ANSWER_CACHE.write_text(json.dumps(cache), encoding="utf-8")
            return text
        except (ClientError, ServerError) as exc:
            msg = str(exc)
            # a per-day quota does not recover by waiting; only retry the
            # per-minute and capacity failures
            if "PerDay" in msg:
                raise DailyQuotaExhausted(msg) from exc
            transient = "RESOURCE_EXHAUSTED" in msg or "503" in msg
            if not transient or attempt == 4:
                raise
            wait = 20 * (attempt + 1)
            print(f"  {type(exc).__name__}, retrying in {wait}s", file=sys.stderr)
            time.sleep(wait)


def evaluate(name: str, chunks: list, corpus: str, q_vectors: list,
             do_answer: bool, top_k: int, budget: int) -> dict:
    c_vectors = embed(chunks, "RETRIEVAL_DOCUMENT")
    stats = {"coverage": 0, "retrieval": 0, "answer": 0, "rows": [],
             "quota_blocked": False}

    for (question, needles, channel), qv in zip(QUESTIONS, q_vectors):
        covered = contains_all(corpus, needles)
        ranked = sorted(range(len(chunks)),
                        key=lambda i: cosine(qv, c_vectors[i]), reverse=True)
        if budget:
            picked, used = [], 0
            for i in ranked:
                if picked and used + len(chunks[i]) > budget:
                    break
                picked.append(chunks[i])
                used += len(chunks[i])
        else:
            picked = [chunks[i] for i in ranked[:top_k]]
        retrieved = "\n\n".join(picked)
        hit = contains_all(retrieved, needles)

        answered = None
        if do_answer and not stats["quota_blocked"]:
            try:
                answered = contains_all(answer_from(retrieved, question), needles)
            except DailyQuotaExhausted:
                stats["quota_blocked"] = True
                print("  daily generate quota exhausted; remaining answers "
                      "unmeasured (retrieval numbers are unaffected)",
                      file=sys.stderr)

        stats["coverage"] += covered
        stats["retrieval"] += hit
        stats["answer"] += bool(answered)
        stats["rows"].append((question, channel, covered, hit, answered))

    return stats


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--document", default="out_document.md")
    ap.add_argument("--records", default="out_records_converted.yaml")
    ap.add_argument("--top-k", type=int, default=TOP_K,
                    help="chunks retrieved per question")
    ap.add_argument("--char-budget", type=int, default=0,
                    help="retrieve until this many chars instead of a fixed k")
    ap.add_argument("--answer", action="store_true",
                    help="also generate answers from retrieved text (costs calls)")
    args = ap.parse_args()

    doc = open(args.document, encoding="utf-8").read()
    rec = open(args.records, encoding="utf-8").read()

    formats = {
        "document": (chunk_document(doc), doc),
        "records": (chunk_records(rec), rec),
    }
    for name, (chunks, _) in formats.items():
        sizes = [len(c) for c in chunks]
        print(f"{name}: {len(chunks)} chunks, "
              f"mean {sum(sizes) // len(sizes)} chars, max {max(sizes)}")
    print()

    q_vectors = embed([q for q, _, _ in QUESTIONS], "RETRIEVAL_QUERY")
    results = {n: evaluate(n, c, corpus, q_vectors, args.answer,
                           args.top_k, args.char_budget)
               for n, (c, corpus) in formats.items()}

    n = len(QUESTIONS)
    header = f"{'question':52} {'chan':7} {'document':22} {'records'}"
    print(header)
    print("-" * len(header))
    for i, (question, needles, channel) in enumerate(QUESTIONS):
        cells = []
        for name in ("document", "records"):
            _, _, covered, hit, answered = results[name]["rows"][i]
            cell = ("cov " if covered else "NO-COV ") + ("ret" if hit else "NO-RET")
            if answered is not None:
                cell += " ans" if answered else " NO-ANS"
            cells.append(cell)
        print(f"{question[:50]:52} {channel:7} {cells[0]:22} {cells[1]}")

    print()
    for name in ("document", "records"):
        s = results[name]
        line = f"{name:9} coverage {s['coverage']}/{n}   retrieval {s['retrieval']}/{n}"
        if args.answer:
            line += f"   answered {s['answer']}/{n}"
        print(line)

    print()
    for channel in ("visual", "spoken"):
        idx = [i for i, (_, _, c) in enumerate(QUESTIONS) if c == channel]
        parts = []
        for name in ("document", "records"):
            hits = sum(results[name]["rows"][i][3] for i in idx)
            parts.append(f"{name} {hits}/{len(idx)}")
        print(f"retrieval on {channel:7} answers:  " + "   ".join(parts))


if __name__ == "__main__":
    main()
