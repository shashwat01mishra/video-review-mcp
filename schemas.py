"""
Two output schemas for the video review tool.

They differ in ONE structural decision, and everything else follows from it:

    SCHEMA_DOCUMENT  — Gemini writes a document. A chunker cuts it later.
    SCHEMA_RECORDS   — Gemini emits the units directly. No chunker.

That is the actual axis. Not markdown-vs-YAML, not prose-vs-fields.
The question is whether the boundary decision is made by the model that
watched the video (which has the semantics) or by a similarity metric
applied afterward (which does not).

Everything else about SCHEMA_RECORDS — the redundant `context` line, the
no-pronouns rule, the one-claim-per-unit rule — is downstream of that
choice. Once a unit is going to be read alone, it has to survive alone.
"""

# ---------------------------------------------------------------------------
# A: document-shaped
# ---------------------------------------------------------------------------
# Written to be the GOOD version of the document approach, not a strawman.
# The timeline states claims rather than naming topics, which is the single
# biggest quality difference in practice and costs nothing.
#
# Read whole, this is better than B: it has narrative order, it reads top to
# bottom, and it does not repeat itself. Chunked, it degrades — prose blocks
# have to be cut somewhere, and wherever you cut them the pronouns break.

SCHEMA_DOCUMENT = """You are producing a structured reference document from \
this video for someone who has NOT watched it and will work from your notes \
alone. Output ONLY the content below — no preamble, no meta-commentary.

<video_summary>
2-4 sentences: what this video is, what it covers, why someone would \
reference it.
</video_summary>

<timeline>
A markdown table with columns: Time | Claim | Channel

- Time: mm:ss where the segment starts.
- Claim: what was actually asserted, not what was discussed. Write \
"outlet temperature falls to 40 °C in counterflow" — NOT "discusses \
cooling". A row that names a topic without asserting anything is a wasted \
row; cut it.
- Channel: "spoken", "visual", or "both". visual = shown on screen and \
never said aloud.

Reproduce all numbers, units, and names exactly. Never round.
</timeline>

<visual_notes>
Prose. Content that appeared ONLY on screen — slide text, diagrams, code, \
figures, UI state — and was never spoken. State what it said or showed, \
with exact values. If there is nothing, write "Nothing visual-only of note."
</visual_notes>

<spoken_notes>
Prose. The substantive explanations and arguments from the narration — \
mechanisms, definitions, reasoning, caveats. Do not restate the timeline; \
this is for the content that needs more than a row.
</spoken_notes>

<open_questions>
Anything inaudible, illegible, ambiguous, or worth re-checking against the \
video. If nothing, write "None."
</open_questions>
{focus_line}"""

# ---------------------------------------------------------------------------
# B: record-shaped
# ---------------------------------------------------------------------------
# A stream of YAML documents. Each is a self-contained knowledge unit.
#
# Chunking is `split on ---`. There is no boundary-detection step, no
# threshold, no embedding model involved in deciding where units end.
#
# The `context` line is deliberately redundant across units. That redundancy
# is not waste: at retrieval time the neighbouring units are gone, so the
# context they would have supplied has to be inside the unit or it does not
# exist.

SCHEMA_RECORDS = """You are extracting this video into self-contained \
knowledge units for a retrieval system. Each unit will be read ALONE, with \
no surrounding text, by someone who has not seen the video and cannot see \
any other unit.

Output a stream of YAML documents separated by `---`. No preamble, no \
summary, no conclusion.

Each unit has this shape:

---
id: u01
time: "14:32"
channel: spoken | visual | both
type: claim | definition | procedure | example | correction | aside
confidence: high | medium | low
context: >
  One line naming the subject and setting. This WILL be redundant with
  other units. That is intended — write it in full every time.
statement: >
  What was actually said or shown. See the rules below.
relates_to: [u07]
relation: contradicts | supports | depends_on
---

Omit `relates_to` and `relation` when there is no such link. Do not invent \
links to fill the field.

RULES FOR `statement` — these are the entire point of this format:

1. NO PRONOUNS pointing outside the unit. Never "it", "this", "that", \
"the above", "as mentioned earlier". Name the subject every time, even \
when it reads repetitively. Repetition is correct here.

2. STATE THE MECHANISM, NOT THE TOPIC. "The speaker discusses cooling" \
names a subject and asserts nothing — it is useless retrieved. Write what \
was claimed and why: "Outlet temperature falls to 40 °C because the \
counterflow arrangement brings both streams near thermal equilibrium."

3. NUMBERS, UNITS, AND NAMES EXACTLY as given. Never round, never \
paraphrase a figure, never approximate a name.

4. ONE CLAIM PER UNIT. A segment containing three claims becomes three \
units, each with its own timestamp.

5. SELF-CONTAINMENT TEST: if the statement cannot be understood without \
reading another unit, it is wrong. Rewrite it with the missing context \
folded in.

FIELD NOTES:

`channel` — what actually carried the information. Use "visual" for \
anything shown but never spoken. This field is the record of what a \
transcript alone would have lost, so be accurate.

`confidence` — high: clearly stated or clearly legible. medium: audible \
but partly unclear, or on-screen but small/brief. low: inferred from \
context, or genuinely ambiguous.

Emit units in the order they occur in the video.
{focus_line}"""

SCHEMAS = {
    "document": SCHEMA_DOCUMENT,
    "records": SCHEMA_RECORDS,
}
