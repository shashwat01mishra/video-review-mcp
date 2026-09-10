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

# ---------------------------------------------------------------------------
# B2: record-shaped, second attempt
# ---------------------------------------------------------------------------
# v1 contained both rules it broke. "ONE CLAIM PER UNIT" was rule 4, and the
# `channel` note already asked for visual-only content explicitly. It produced
# 8 units and zero visual units anyway, against A's 27 claims and 2 visual
# rows on the same video.
#
# So the failure was not a missing instruction. Under a prompt 55% longer than
# A's carrying five numbered rules, the model satisfied the constraints that
# are structurally visible in the output — YAML shape, self-containment — and
# dropped the diffuse ones. Three changes follow from that reading:
#
#   1. Density as a LOCAL obligation, not a global count. "Walk it in 30s
#      windows and emit every claim in each" is checkable per window. "Aim
#      for 20-40 units" is a target models approximate and miss.
#
#   2. Visual content gets its own PASS with a forced negative. In A, the
#      thing that works is not the <visual_notes> heading — it is the closing
#      "if there is nothing, write 'Nothing visual-only of note.'" Mandatory
#      output even when empty. An enum value can go unselected in silence and
#      leave no trace of the omission; a required pass cannot.
#
#   3. `confidence` dropped. v1 defined high/medium/low with concrete criteria
#      and still emitted `high` 8 times out of 8. That is self-assessed
#      confidence being unreliable, not an underspecified rule — and a
#      constant that looks like a signal is worse than no field, because
#      something downstream will eventually filter on it.
#
# `relates_to`/`relation` also dropped: it fired once in 8 units and cost two
# lines of spec. Cheap to restore if the graph links turn out to matter.

SCHEMA_RECORDS_V2 = """You are extracting this video into self-contained \
knowledge units for a retrieval system. Each unit will be read ALONE, with \
no surrounding text, by someone who has not seen the video and cannot see \
any other unit.

Output a stream of YAML documents separated by `---`. Do not wrap the YAML \
in prose — no preamble or closing remarks of your own. Content from the \
video's own summary, recap, or concluding sections IS in scope and must be \
emitted as units like any other content.

Each unit has this shape:

---
id: u01
time: "14:32"
on_screen: true
spoken: true
type: claim | definition | procedure | example | correction | aside
context: >
  One line naming the subject and setting. This WILL be redundant with
  other units. That is intended — write it in full every time.
statement: >
  What was actually said or shown, under the rules below.
---

`on_screen` and `spoken` are two INDEPENDENT yes/no questions about the same \
unit. Answer each by looking at that one channel: was this visible on \
screen, yes or no — was this said aloud, yes or no. Both are true for a \
great deal of video content. Never pick a single "primary" channel.

RULES FOR `statement`:

1. NO PRONOUNS pointing outside the unit. Never "it", "this", "that", "as \
mentioned earlier". Name the subject every time. Repetition is correct here.

2. STATE THE MECHANISM, NOT THE TOPIC. "The speaker discusses cooling" \
asserts nothing. Write what was claimed and why: "Outlet temperature falls \
to 40 °C because the counterflow arrangement brings both streams near \
thermal equilibrium."

3. NUMBERS, UNITS, AND NAMES EXACTLY as given. Never round or approximate.

4. SELF-CONTAINMENT TEST: if the statement cannot be understood without \
reading another unit, rewrite it with the missing context folded in.

PASS 1 — walk the video in 30-second windows from start to end. In each \
window, emit one unit for every distinct claim made in that window. A window \
containing four claims produces four units. Do NOT merge claims that merely \
share a topic: "the protocol defines Tools, Resources, Prompts and Context" \
is four claims and becomes four units, not one.

PASS 2 — go back over the video and attend ONLY to what is visible on \
screen: diagram contents and labels, slide text, code, figures, UI state, \
titles, name captions. Emit a unit for EVERY such artifact, exhaustively. Do \
NOT skip an artifact because PASS 1 already covered it — duplicates are \
expected and are removed automatically afterwards, so emitting a unit twice \
is correct and omitting one is not. A single dense diagram may produce five \
or more units by itself. Quote on-screen text exactly as written. If the \
video genuinely shows nothing at all, emit one unit with `type: aside` \
saying so — you must output something for PASS 2 either way.
{focus_line}"""

# ---------------------------------------------------------------------------
# C: document -> records, text only, no video
# ---------------------------------------------------------------------------
# Four records configs were tried against the video directly and produced 8,
# 19, 28 and 13 units on the same seven-minute clip. The diagram labels — the
# single highest-value item, because they exist only in the visual channel —
# survived in one of those four runs.
#
# The variance is inherent to the request, not to the wording. Asking for
# enumerated output makes the model take N discrete decisions (is this a unit,
# does it clear the bar, was it already covered), each a coin flip with an
# invisible bias. Prose has no cardinality: <visual_notes> is written until it
# is done, with no per-item decision to get wrong.
#
# So the discretization moves off the video call. A watches the video and
# writes the document; this prompt converts that document into records in a
# second, text-only call.
#
# This does NOT weaken the premise in the module docstring. A's timeline is
# already one claim per row, and those boundaries were decided by the model
# that watched the video. Nothing here re-cuts them by similarity — the
# conversion inherits the boundaries and adds the self-containment that makes
# a unit survive being read alone.
#
# `channel` stops being a judgement and becomes a lookup: the timeline carries
# its own Channel column, and anything under <visual_notes> is on-screen and
# not spoken by construction of that section.

SCHEMA_DOC_TO_RECORDS = """Below is a structured reference document produced \
from a video. Convert it into self-contained knowledge units for a retrieval \
system. Each unit will be read ALONE, with no surrounding text, by someone \
who cannot see the document or any other unit.

Output a stream of YAML documents separated by `---`. Do not wrap the output \
in a code fence. No preamble and no closing remarks of your own.

---
id: u01
time: "14:32"
on_screen: true
spoken: true
type: claim | definition | procedure | example | correction | aside
context: >
  One line naming the subject and setting. This WILL be redundant with
  other units. That is intended — write it in full every time.
statement: >
  The claim itself, under the rules below.
---

WHAT BECOMES A UNIT — do not decide this yourself, read it off the document:

- Every row of the timeline table becomes exactly one unit. Do not merge two \
rows and do not split one row. The row boundaries were chosen by the system \
that watched the video; keep them.
- Every distinct item in <visual_notes> becomes one unit. A diagram listing \
four labels is four units, one per label, each quoting the label exactly.
- Every substantive point in <spoken_notes> that is not already a timeline \
row becomes one unit.

SETTING THE TWO FLAGS — read these off the document, do not judge them:

- Timeline row marked "both"    -> on_screen: true,  spoken: true
- Timeline row marked "spoken"  -> on_screen: false, spoken: true
- Timeline row marked "visual"  -> on_screen: true,  spoken: false
- Anything from <visual_notes>  -> on_screen: true,  spoken: false
- Anything from <spoken_notes>  -> on_screen: false, spoken: true

Use the timestamp given in the row. For a <visual_notes> or <spoken_notes> \
item with no timestamp of its own, use the timestamp of the nearest timeline \
row on the same subject.

RULES FOR `statement`:

1. NO PRONOUNS pointing outside the unit. Never "it", "this", "that", "as \
mentioned earlier". Name the subject every time. Repetition is correct here.

2. ADD NOTHING. Every fact in your output must appear in the document below. \
Do not infer, extrapolate, or supply background knowledge. If the document \
does not say it, it does not go in a unit.

3. NUMBERS, UNITS, NAMES, AND QUOTED ON-SCREEN TEXT EXACTLY as the document \
gives them. Never round, never paraphrase a figure, never re-word a quotation.

4. SELF-CONTAINMENT TEST: if the statement cannot be understood without \
reading another unit, rewrite it with the missing context folded in. This is \
the one place you add words — the context comes from elsewhere in the \
document, never from outside it.

DOCUMENT:

{document}"""

SCHEMAS = {
    "document": SCHEMA_DOCUMENT,
    "records": SCHEMA_RECORDS,
    "records_v2": SCHEMA_RECORDS_V2,
}
