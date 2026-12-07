"""Measurements of the search for personal data on the corpus references:
what each source adds, what the filter does, and what GLiNER does by
itself with other prompts and thresholds.

`tools/corpus.py` has the command (`sources`). The design, and what the
first run led to, is in `docs/local/DETECTION-EXPERIMENT.md`.

Nothing here changes the program. The search is the program's own
(`findings.detect`): for the length of a run its list of sources and its
filter are swapped for the chosen ones. Each source reads each turn once;
what it returned is kept in the case's `out/` folder, because the models
are slow and the tables need many runs.

Cases are printed by number, in the order of `corpus.py list`: the names
of private cases stay out of the reports.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import time
from collections import Counter
from dataclasses import dataclass, replace

import corpus

# What a source returns is kept under this number; raise it when the
# sources below change, so that old files are not read.
KEPT_FORMAT = 4

# GLiNER is asked once, at the lowest threshold; the higher ones are cut
# from what it returned.
THRESHOLDS = (0.3, 0.4, 0.5, 0.6, 0.7)

# Label prompts to try GLiNER with, next to the program's own ("today").
PROMPTS = {
    "one per category": {
        "человек": "person",
        "организация": "org",
        "место": "place",
        "возраст": "age",
        "дата рождения": "birth",
    },
}

CATEGORIES = ("person", "org", "place")


def _parts() -> dict:
    """The sources that need no model loaded on demand, in the program's order."""

    from alumenans.detection.curated import curated_spans
    from alumenans.detection.patterns import contact_spans
    from alumenans.detection.spans import natasha_spans

    return {"contact": contact_spans, "natasha": natasha_spans, "public list": curated_spans}


PART_NAMES = ("contact", "natasha", "public list")
ALL = PART_NAMES + ("gliner",)


def _today() -> tuple[str, float]:
    """The program's prompts and threshold for GLiNER."""

    from alumenans.detection.spans import GLINER_THRESHOLD

    return ("today", GLINER_THRESHOLD)


def _prompts() -> dict:
    from alumenans.detection.spans import GLINER_LABELS

    return {"today": dict(GLINER_LABELS), **PROMPTS}


def _gliner(text: str, labels: dict) -> list[dict]:
    """As `spans.gliner_spans`, with the labels given, the lowest threshold
    and the model's score kept."""

    from alumenans.detection.models import gliner_model

    model = gliner_model()
    out = []
    step = 1200
    for start in range(0, len(text), step):
        for found in model.predict_entities(text[start : start + step], list(labels), threshold=THRESHOLDS[0]):
            out.append(
                {
                    "start": start + found["start"],
                    "stop": start + found["end"],
                    "cat": labels[found["label"]],
                    "by": "gliner",
                    "score": float(found["score"]),
                }
            )
    return out


# ---------------------------------------------------------------------------
# A case: its reference, its marks, and what each source returned
# ---------------------------------------------------------------------------


@dataclass
class Read:
    number: int
    transcript: object
    # The marks, each with its turn: {"turn", "start", "stop", "cat", "text"}.
    marks: list[dict]
    words: int
    # Source -> turn text -> the spans it returned.
    kept: dict
    seconds: dict


def read_case(number: int, case: corpus.Case) -> Read:
    from alumenans.document.transcript import from_machine_turns

    corpus._detection_models()
    corpus._reset_shared_state(case)
    text = case.reference_path.read_text(encoding="utf-8")
    reference, marks = corpus.parse_marked_reference(text)
    spoken = [(turn, found) for turn, found in zip(reference.turns, marks) if turn.text.strip()]
    transcript = from_machine_turns(
        [
            {"speaker": turn.speaker, "words": [{"text": turn.text, "start": place, "end": place + 1}]}
            for place, (turn, _) in enumerate(spoken)
        ]
    )
    listed = [dict(mark, turn=place) for place, (_, found) in enumerate(spoken) for mark in found]
    texts = [turn.text for turn in transcript.turns]

    path = case.folder / "out" / "sources.json"
    digest = hashlib.sha256(json.dumps([KEPT_FORMAT, texts, _prompts()]).encode()).hexdigest()
    if path.is_file():
        stored = json.loads(path.read_text(encoding="utf-8"))
        if stored.get("digest") == digest:
            return Read(number, transcript, listed, len(list(transcript.words())), stored["kept"], stored["seconds"])

    kept, seconds = {}, {}
    sources = dict(_parts())
    for name, labels in _prompts().items():
        sources["gliner/" + name] = lambda turn_text, labels=labels: _gliner(turn_text, labels)
    for name, source in sources.items():
        began = time.perf_counter()
        kept[name] = {turn_text: source(turn_text) for turn_text in texts}
        seconds[name] = time.perf_counter() - began
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"digest": digest, "kept": kept, "seconds": seconds}, ensure_ascii=False), encoding="utf-8")
    return Read(number, transcript, listed, len(list(transcript.words())), kept, seconds)


# ---------------------------------------------------------------------------
# One run of the program's search with a chosen setup
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Setup:
    parts: tuple[str, ...] = ALL
    # Whether the program's filter is on.
    filtered: bool = True
    # GLiNER's prompts and threshold; None for the program's.
    gliner: tuple[str, float] | None = None

    def without(self, *parts: str) -> "Setup":
        return replace(self, parts=tuple(p for p in self.parts if p not in parts))

    def only(self, *parts: str) -> "Setup":
        return replace(self, parts=parts)

    def unfiltered(self) -> "Setup":
        return replace(self, filtered=False)


_RUNS: dict = {}


def run(read: Read, setup: Setup) -> list[dict]:
    """The findings of the program's search on the case with this setup:
    {"turn", "start", "stop", "cat", "by", "text", "hit"}."""

    key = (read.number, setup)
    if key not in _RUNS:
        _RUNS[key] = _run(read, setup)
    return _RUNS[key]


def _run(read: Read, setup: Setup) -> list[dict]:
    from alumenans.detection import findings
    from alumenans.document.transcript import span_words, word_ranges

    def kept(name):
        return lambda text: [dict(span) for span in read.kept[name][text]]

    def gliner(text):
        prompts, threshold = setup.gliner or _today()
        return [dict(span) for span in read.kept["gliner/" + prompts][text] if span["score"] >= threshold]

    swapped = {
        "SOURCES": tuple(kept(name) for name in PART_NAMES if name in setup.parts),
        "gliner_spans": gliner,
        "MODEL_STATE": {"gliner": "ready" if "gliner" in setup.parts else "off"},
    }
    if not setup.filtered:
        swapped["keep_entity_span"] = lambda text, span: True
    with _swapped(findings, swapped):
        found = findings.detect(read.transcript)

    transcript = read.transcript
    listed = []
    for finding in found:
        place, first = transcript.positions[finding.span[0]]
        _, last = transcript.positions[finding.span[1]]
        ranges = word_ranges(transcript.turns[place])
        item = {
            "turn": place,
            "start": ranges[first][0],
            "stop": ranges[last][1],
            "cat": finding.category,
            "by": finding.source,
            "text": " ".join(word.text for word in span_words(transcript, finding.span)),
        }
        item["hit"] = any(_overlap(item, mark) for mark in read.marks)
        listed.append(item)
    return listed


@contextlib.contextmanager
def _swapped(module, values: dict):
    before = {name: getattr(module, name) for name in values}
    for name, value in values.items():
        setattr(module, name, value)
    try:
        yield
    finally:
        for name, value in before.items():
            setattr(module, name, value)


def _overlap(first: dict, second: dict) -> bool:
    return (
        first["turn"] == second["turn"]
        and first["start"] < second["stop"]
        and first["stop"] > second["start"]
    )


def marks_found(read: Read, setup: Setup) -> list[bool]:
    """For each mark of the case, whether a finding of the run overlaps it."""

    found = run(read, setup)
    return [any(_overlap(finding, mark) for finding in found) for mark in read.marks]


# ---------------------------------------------------------------------------
# Numbers
# ---------------------------------------------------------------------------


def _base(category: str) -> str:
    return category.split(":")[0]


def _is(category: str | None):
    return lambda item: category is None or _base(item["cat"]) == category


def score(reads: list[Read], setup: Setup, category: str | None = None) -> dict:
    """Findings, hits, false alarms, marks and marks found, over the cases.
    With a category: the findings of that category, the marks of that
    category."""

    wanted = _is(category)
    numbers = Counter()
    for read in reads:
        found = [finding for finding in run(read, setup) if wanted(finding)]
        numbers["findings"] += len(found)
        numbers["hits"] += sum(finding["hit"] for finding in found)
        hit = marks_found(read, setup)
        marks = [was for mark, was in zip(read.marks, hit) if wanted(mark)]
        numbers["marks"] += len(marks)
        numbers["marks_found"] += sum(marks)
    numbers["false_alarms"] = numbers["findings"] - numbers["hits"]
    return dict(numbers)


def _share(part: int, whole: int) -> str:
    return f"{100 * part / whole:.0f}%" if whole else "n/a"


def _recall(numbers: dict) -> str:
    return f"{numbers['marks_found']} of {numbers['marks']} ({_share(numbers['marks_found'], numbers['marks'])})"


def _precision(numbers: dict) -> str:
    return _share(numbers["hits"], numbers["findings"])


def only_marks(read: Read, setup: Setup, rest: Setup, category: str | None = None) -> list[dict]:
    """The marks the first setup finds and the second does not."""

    wanted = _is(category)
    return [
        mark
        for mark, here, there in zip(read.marks, marks_found(read, setup), marks_found(read, rest))
        if here and not there and wanted(mark)
    ]


def only_false_alarms(read: Read, setup: Setup, rest: Setup, category: str | None = None) -> list[dict]:
    """The false alarms of the first setup that no finding of the second
    overlaps."""

    wanted = _is(category)
    others = run(read, rest)
    return [
        finding
        for finding in run(read, setup)
        if not finding["hit"] and wanted(finding) and not any(_overlap(finding, other) for other in others)
    ]


def _table(header: list[str], rows: list[list]) -> None:
    print("| " + " | ".join(header) + " |")
    print("|" + "---|" * len(header))
    for row in rows:
        print("| " + " | ".join(str(cell) for cell in row) + " |")
    print()


def _context(read: Read, item: dict, width: int = 40) -> str:
    text = read.transcript.turns[item["turn"]].text
    before = text[max(0, item["start"] - width) : item["start"]]
    after = text[item["stop"] : item["stop"] + width]
    return f"…{before}[{text[item['start'] : item['stop']]}]{after}…"


def _wordings(items: list[dict], limit: int = 60) -> str:
    counted = Counter((item["text"].strip(" .,!?…:;«»\"()"), _base(item["cat"])) for item in items)
    listed = [
        f"{wording} ({category}{', ' + str(count) if count > 1 else ''})"
        for (wording, category), count in counted.most_common(limit)
    ]
    more = len(counted) - limit
    return "; ".join(listed) + (f"; and {more} more wordings" if more > 0 else "")


# ---------------------------------------------------------------------------
# The report of `sources`
# ---------------------------------------------------------------------------


def report_sources(cases: list[tuple[int, corpus.Case]]) -> None:
    reads = []
    for number, case in cases:
        if not case.reference_path.is_file():
            print(f"Case {number}: no reference, skipped.")
            continue
        reads.append(read_case(number, case))
    if not reads:
        return

    print("## The corpus\n")
    _table(
        ["Case", "Words", "Marks", *CATEGORIES, "other kinds"],
        [
            [
                read.number,
                read.words,
                len(read.marks),
                *(sum(_base(mark["cat"]) == category for mark in read.marks) for category in CATEGORIES),
                sum(_base(mark["cat"]) not in CATEGORIES for mark in read.marks),
            ]
            for read in reads
        ],
    )

    today = Setup()
    for title, base in (("the filter on", today), ("the filter off", today.unfiltered())):
        print(f"## Each source, {title}\n")
        print(
            "A source's row is the search with that source alone (repeats of its wordings included). "
            "\"Only\" and \"recall without it\" compare with the search with every other source.\n"
        )
        for category in (None, *CATEGORIES):
            print(f"**{category or 'Every category'}, all cases**\n")
            _source_table(reads, base, category)
        print("**Every category, case by case: marks found / marks only it finds / false alarms only it makes**\n")
        _table(
            ["Source", *(f"Case {read.number}" for read in reads)],
            [
                [
                    name,
                    *(
                        "{} / {} / {}".format(
                            score([read], base.only(name))["marks_found"],
                            len(only_marks(read, base.only(name), base.without(name))),
                            len(only_false_alarms(read, base.only(name), base.without(name))),
                        )
                        for read in reads
                    ),
                ]
                for name in ALL
            ],
        )
        row = score(reads, base)
        print(
            f"Everything together, {title}: {row['findings']} findings, recall {_recall(row)}, "
            f"precision {_precision(row)}, {row['false_alarms']} false alarms.\n"
        )

    print("## What only one source finds, the filter on\n")
    for name in ALL:
        print(f"**{name}**\n")
        lost = [(read, mark) for read in reads for mark in only_marks(read, today.only(name), today.without(name))]
        print(f"Marks no other source finds ({len(lost)}):\n")
        _lost(lost, 120)
        alarms = [
            alarm for read in reads for alarm in only_false_alarms(read, today.only(name), today.without(name))
        ]
        print(f"False alarms no other source makes ({len(alarms)}): {_wordings(alarms)}\n")

    alarms = [finding for read in reads for finding in run(read, today) if not finding["hit"]]
    print(f"## Every false alarm, the filter on ({len(alarms)})\n")
    print(_wordings(alarms, 300) + "\n")
    removed = [alarm for read in reads for alarm in only_false_alarms(read, today.unfiltered(), today)]
    print(f"## What the filter removes ({len(removed)} false alarms)\n")
    print(_wordings(removed, 300) + "\n")
    lost = [(read, mark) for read in reads for mark in only_marks(read, today.unfiltered(), today)]
    print(f"The marks the search loses to the filter ({len(lost)}):\n")
    _lost(lost)
    _report_gliner(reads)
    _report_place_kinds(reads)
    _report_time(reads)


def _source_table(reads: list[Read], base: Setup, category: str | None) -> None:
    rows = []
    for name in ALL:
        alone, rest = base.only(name), base.without(name)
        numbers = score(reads, alone, category)
        rows.append(
            [
                name,
                numbers["findings"],
                numbers["hits"],
                numbers["marks_found"],
                sum(len(only_marks(read, alone, rest, category)) for read in reads),
                numbers["false_alarms"],
                sum(len(only_false_alarms(read, alone, rest, category)) for read in reads),
                _recall(score(reads, rest, category)),
            ]
        )
    _table(
        ["Source", "Findings", "Hits", "Marks found", "Only marks", "False alarms", "Only false alarms", "Recall without it"],
        rows,
    )


def _report_gliner(reads: list[Read]) -> None:
    print("## GLiNER by itself\n")
    print("Every other source off. The program's filter on, then off.\n")
    for title, filtered in (("filter on", True), ("filter off", False)):
        rows = []
        for prompts in _prompts():
            for threshold in THRESHOLDS:
                setup = Setup(("gliner",), filtered, (prompts, threshold))
                numbers = score(reads, setup)
                rows.append(
                    [
                        prompts,
                        threshold,
                        numbers["findings"],
                        _recall(numbers),
                        _precision(numbers),
                        numbers["false_alarms"],
                        *(_recall(score(reads, setup, category)) for category in CATEGORIES),
                    ]
                )
        print(f"**{title}**\n")
        _table(
            ["Prompts", "Threshold", "Findings", "Recall", "Precision", "False alarms",
             *(f"Recall, {category}" for category in CATEGORIES)],
            rows,
        )
    print("The prompts:\n")
    for name, labels in _prompts().items():
        print(f"- {name}: " + "; ".join(f"«{label}» → {category}" for label, category in labels.items()))
    print()


def _lost(lost: list[tuple[Read, dict]], most: int = 40) -> None:
    """The marks, each in its sentence; a long list as wordings only."""

    if len(lost) > most:
        print(_wordings([mark for _, mark in lost], 200) + "\n")
        return
    for read, mark in lost:
        print(f"- case {read.number}, {mark['cat']}: {_context(read, mark)}")
    print()


def _report_place_kinds(reads: list[Read]) -> None:
    """Whether GLiNER tells a city from a country. The marks say only
    "place", so this is a list to read, not a score."""

    print("## Kinds of place from GLiNER\n")
    print(
        "GLiNER alone as the program asks it, no filter. For each wording of a place mark, the labels "
        "GLiNER gave the findings that overlap it.\n"
    )
    setup = Setup(("gliner",), False)
    given: dict[str, Counter] = {}
    for read in reads:
        found = run(read, setup)
        for mark in read.marks:
            if _base(mark["cat"]) != "place":
                continue
            labels = [finding["cat"] for finding in found if _overlap(finding, mark)]
            given.setdefault(mark["text"], Counter()).update(labels or ["not found"])
    totals = Counter()
    for labels in given.values():
        totals.update(labels)
    print("Over all place marks: " + ", ".join(f"{label} {count}" for label, count in totals.most_common()) + "\n")
    _table(
        ["Marked place", "What GLiNER called it"],
        [
            [wording, ", ".join(f"{label} {count}" if count > 1 else label for label, count in labels.most_common())]
            for wording, labels in sorted(given.items())
        ],
    )


def _report_time(reads: list[Read]) -> None:
    print("## Time\n")
    words = sum(read.words for read in reads)
    names = list(reads[0].seconds)
    _table(
        ["Source", "Seconds", "Seconds per thousand words"],
        [
            [name, f"{total:.1f}", f"{1000 * total / words:.2f}"]
            for name in names
            for total in [sum(read.seconds.get(name, 0.0) for read in reads)]
        ],
    )
    print("Each source read each turn once, on this machine; the model's first call includes loading it.\n")
