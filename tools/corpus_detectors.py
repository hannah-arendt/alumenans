"""Measurements of the search for personal data on the corpus references:
what each detector of a language adds, what the detectors that only speak
against remove, and what a detector that asks GLiNER does by itself at
other thresholds.

`tools/corpus.py` has the command (`detectors`).

Nothing here changes the program. The search is the program's own
(`findings.claims` and the policy, `findings.findings`), given chosen
detectors. The cases are measured language by language, each with the
detectors of its language's pack. Each detector reads each turn once; what
it returned is kept in the case's `out/` folder, because the models are
slow and the tables need many runs.

Cases are printed by number, in the order of `corpus.py list`: the names
of private cases stay out of the reports.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from dataclasses import dataclass, replace

import corpus
import metrics

# What the detectors return is kept under this number; raise it when the
# form of what is kept changes, so that old files are not read.
KEPT_FORMAT = 6

# A detector that asks GLiNER is asked once, at the lowest of these and of
# the program's own threshold; the higher ones are cut from what it returned.
THRESHOLDS = (0.3, 0.4, 0.5, 0.6, 0.7)

CATEGORIES = ("person", "org", "place")


# ---------------------------------------------------------------------------
# A case: its reference, its marks, and what each detector returned
# ---------------------------------------------------------------------------


@dataclass
class Read:
    number: int
    transcript: object
    # The marks, each with its turn: {"turn", "start", "stop", "cat", "text"}.
    marks: list[dict]
    words: int
    # Detector -> turn text -> what it returned.
    kept: dict
    seconds: dict
    # The detectors that ask GLiNER, each with the threshold the program
    # cuts its answers at.
    thresholds: dict
    # The detectors that only speak against: the "filter" of the tables.
    filters: tuple[str, ...] = ()


def _code(language) -> str:
    """The source of everything that reads the text for this language: when
    it changes, what was kept is of no use."""

    from alumenans.paths import PACKAGE_DIR

    pack = PACKAGE_DIR / "languages" / language.code
    files = [*(PACKAGE_DIR / "detection").glob("*.py"), *pack.rglob("*.py"), *pack.rglob("*.txt")]
    return "".join(path.read_text(encoding="utf-8") for path in sorted(files))


def read_case(number: int, case: corpus.Case) -> Read:
    from alumenans.detection.detectors import gliner
    from alumenans.document.transcript import from_machine_turns

    language = case.pack
    corpus._detection_models(language)
    text = case.reference_path.read_text(encoding="utf-8")
    reference, marks = corpus.parse_marked_reference(text, language)
    spoken = [(turn, found) for turn, found in zip(reference.turns, marks) if turn.text.strip()]
    transcript = from_machine_turns(
        [
            {"speaker": turn.speaker, "words": [{"text": turn.text, "start": place, "end": place + 1}]}
            for place, (turn, _) in enumerate(spoken)
        ]
    )
    listed = [dict(mark, turn=place) for place, (_, found) in enumerate(spoken) for mark in found]
    texts = [turn.text for turn in transcript.turns]
    words = len(list(transcript.words()))

    asked = {detector.name: detector.asks for detector in language.detectors if detector.asks}
    thresholds = {name: threshold for name, (_, threshold) in asked.items()}
    lowest = {name: min(threshold, *THRESHOLDS) for name, threshold in thresholds.items()}
    readers = {
        detector.name: gliner(asked[detector.name][0], lowest[detector.name]).read
        if detector.name in asked
        else detector.read
        for detector in language.detectors
    }

    path = case.folder / "out" / "detectors.json"
    asking = {name: [dict(prompts), lowest[name]] for name, (prompts, _) in asked.items()}
    digest = hashlib.sha256(json.dumps([KEPT_FORMAT, texts, asking, _code(language)]).encode()).hexdigest()
    if path.is_file():
        stored = json.loads(path.read_text(encoding="utf-8"))
        if stored.get("digest") == digest:
            return Read(number, transcript, listed, words, stored["kept"], stored["seconds"], thresholds)

    kept, seconds = {}, {}
    for name, reader in readers.items():
        began = time.perf_counter()
        kept[name] = {turn_text: [list(found) for found in reader(turn_text)] for turn_text in texts}
        seconds[name] = time.perf_counter() - began
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"digest": digest, "kept": kept, "seconds": seconds}, ensure_ascii=False), encoding="utf-8")
    return Read(number, transcript, listed, words, kept, seconds, thresholds)


def _only_against(reads: list[Read], name: str) -> bool:
    """Whether everything the detector returned on these cases speaks
    against (a score under zero)."""

    scores = [found[3] for read in reads for said in read.kept[name].values() for found in said]
    return bool(scores) and all(score < 0 for score in scores)


# ---------------------------------------------------------------------------
# One run of the program's search with a chosen setup
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Setup:
    # The detectors that make claims.
    parts: tuple[str, ...]
    # Whether the detectors that only speak against are on.
    filtered: bool = True
    # Where the answers of the detectors that ask GLiNER are cut; None for
    # the program's own thresholds.
    threshold: float | None = None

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
    from alumenans.detection.detectors import Detector, Found
    from alumenans.document.transcript import span_words, word_ranges

    def kept(name):
        said = read.kept[name]
        cut = (setup.threshold or read.thresholds[name]) if name in read.thresholds else 0.0
        return Detector(name, lambda text: [Found(*item) for item in said[text] if abs(item[3]) >= cut])

    detectors = [kept(name) for name in (*setup.parts, *(read.filters if setup.filtered else ()))]
    found = findings.findings(findings.claims(read.transcript, detectors), read.transcript)

    transcript = read.transcript
    listed = []
    for finding in found:
        place, first = transcript.positions[finding.span[0]]
        _, last = transcript.positions[finding.span[1]]
        ranges = word_ranges(transcript.turns[place])
        listed.append(
            {
                "turn": place,
                "start": ranges[first][0],
                "stop": ranges[last][1],
                "cat": finding.category,
                "by": "+".join(claim.source for claim in finding.because),
                "text": " ".join(word.text for word in span_words(transcript, finding.span)),
            }
        )
    for item, hit in zip(listed, metrics.met(listed, read.marks)):
        item["hit"] = hit
    return listed


def marks_found(read: Read, setup: Setup) -> list[bool]:
    """For each mark of the case, whether a finding of the run overlaps it."""

    return metrics.met(read.marks, run(read, setup))


# ---------------------------------------------------------------------------
# Numbers
# ---------------------------------------------------------------------------


def _is(category: str | None):
    return lambda item: category is None or metrics.base(item["cat"]) == category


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
        if not finding["hit"] and wanted(finding) and not any(metrics.overlap(finding, other) for other in others)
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
    counted = Counter((item["text"].strip(" .,!?…:;«»\"()"), metrics.base(item["cat"])) for item in items)
    listed = [
        f"{wording} ({category}{', ' + str(count) if count > 1 else ''})"
        for (wording, category), count in counted.most_common(limit)
    ]
    more = len(counted) - limit
    return "; ".join(listed) + (f"; and {more} more wordings" if more > 0 else "")


# ---------------------------------------------------------------------------
# The report of `detectors`
# ---------------------------------------------------------------------------


def report_detectors(cases: list[tuple[int, corpus.Case]]) -> None:
    """The report, for the cases of each language apart: their packs do
    not have the same detectors."""

    by_language: dict[str, list[Read]] = {}
    for number, case in cases:
        if not case.reference_path.is_file():
            print(f"Case {number}: no reference, skipped.")
            continue
        by_language.setdefault(case.language, []).append(read_case(number, case))
    for code, reads in by_language.items():
        _report(code, reads)


def _report(code: str, reads: list[Read]) -> None:
    from alumenans import languages

    names = [detector.name for detector in languages.get(code).detectors]
    filters = tuple(name for name in names if _only_against(reads, name))
    for read in reads:
        read.filters = filters
    parts = tuple(name for name in names if name not in filters)
    today = Setup(parts)

    print(f"# Recordings in \"{code}\"\n")
    print(
        f"Detectors that make claims: {', '.join(parts)}. "
        f"Detectors that only speak against (the filter): {', '.join(filters) or 'none'}.\n"
    )
    print("## The corpus\n")
    _table(
        ["Case", "Words", "Marks", *CATEGORIES, "other kinds"],
        [
            [
                read.number,
                read.words,
                len(read.marks),
                *(sum(metrics.base(mark["cat"]) == category for mark in read.marks) for category in CATEGORIES),
                sum(metrics.base(mark["cat"]) not in CATEGORIES for mark in read.marks),
            ]
            for read in reads
        ],
    )

    variants = [("the filter on", today), ("the filter off", today.unfiltered())] if filters else [("no filter", today)]
    for title, base in variants:
        print(f"## Each detector, {title}\n")
        print(
            "A detector's row is the search with that detector alone (repeats of its wordings included). "
            "\"Only\" and \"recall without it\" compare with the search with every other detector.\n"
        )
        for category in (None, *CATEGORIES):
            print(f"**{category or 'Every category'}, all cases**\n")
            _detector_table(reads, base, category)
        print("**Every category, case by case: marks found / marks only it finds / false alarms only it makes**\n")
        _table(
            ["Detector", *(f"Case {read.number}" for read in reads)],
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
                for name in parts
            ],
        )
        row = score(reads, base)
        print(
            f"Everything together, {title}: {row['findings']} findings, recall {_recall(row)}, "
            f"precision {_precision(row)}, {row['false_alarms']} false alarms.\n"
        )

    print("## What only one detector finds\n")
    for name in parts:
        print(f"**{name}**\n")
        lost = [(read, mark) for read in reads for mark in only_marks(read, today.only(name), today.without(name))]
        print(f"Marks no other detector finds ({len(lost)}):\n")
        _lost(lost, 120)
        alarms = [
            alarm for read in reads for alarm in only_false_alarms(read, today.only(name), today.without(name))
        ]
        print(f"False alarms no other detector makes ({len(alarms)}): {_wordings(alarms)}\n")

    alarms = [finding for read in reads for finding in run(read, today) if not finding["hit"]]
    print(f"## Every false alarm ({len(alarms)})\n")
    print(_wordings(alarms, 300) + "\n")
    if filters:
        removed = [alarm for read in reads for alarm in only_false_alarms(read, today.unfiltered(), today)]
        print(f"## What the filter removes ({len(removed)} false alarms)\n")
        print(_wordings(removed, 300) + "\n")
        lost = [(read, mark) for read in reads for mark in only_marks(read, today.unfiltered(), today)]
        print(f"The marks the search loses to the filter ({len(lost)}):\n")
        _lost(lost)
    for detector in languages.get(code).detectors:
        if detector.asks:
            _report_thresholds(reads, detector, bool(filters))
            _report_place_kinds(reads, detector.name)
    _report_time(reads)


def _detector_table(reads: list[Read], base: Setup, category: str | None) -> None:
    rows = []
    for name in base.parts:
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
        ["Detector", "Findings", "Hits", "Marks found", "Only marks", "False alarms", "Only false alarms", "Recall without it"],
        rows,
    )


def _report_thresholds(reads: list[Read], detector, filtered: bool) -> None:
    """A detector that asks GLiNER, alone, with its answers cut at each
    threshold."""

    prompts, own = detector.asks
    print(f"## {detector.name} by itself, by threshold\n")
    print(f"Every other detector that makes claims off. The program cuts its answers at {own}.\n")
    for title, on in (("filter on", True), ("filter off", False)) if filtered else (("no filter", True),):
        rows = []
        for threshold in sorted({*THRESHOLDS, own}):
            setup = Setup((detector.name,), on, threshold)
            numbers = score(reads, setup)
            rows.append(
                [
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
            ["Threshold", "Findings", "Recall", "Precision", "False alarms",
             *(f"Recall, {category}" for category in CATEGORIES)],
            rows,
        )
    print("The prompts: " + "; ".join(f"\"{label}\" for {category}" for label, category in prompts.items()) + "\n")


def _lost(lost: list[tuple[Read, dict]], most: int = 40) -> None:
    """The marks, each in its sentence; a long list as wordings only."""

    if len(lost) > most:
        print(_wordings([mark for _, mark in lost], 200) + "\n")
        return
    for read, mark in lost:
        print(f"- case {read.number}, {mark['cat']}: {_context(read, mark)}")
    print()


def _report_place_kinds(reads: list[Read], name: str) -> None:
    """Whether the detector tells a city from a country. The marks say only
    "place", so this is a list to read, not a score."""

    print(f"## Kinds of place from {name}\n")
    print(
        f"{name} alone as the program asks it, no filter. For each wording of a place mark, the labels "
        "it gave the findings that overlap it.\n"
    )
    setup = Setup((name,), False)
    given: dict[str, Counter] = {}
    for read in reads:
        found = run(read, setup)
        for mark in read.marks:
            if metrics.base(mark["cat"]) != "place":
                continue
            labels = [finding["cat"] for finding in found if metrics.overlap(finding, mark)]
            given.setdefault(mark["text"], Counter()).update(labels or ["not found"])
    totals = Counter()
    for labels in given.values():
        totals.update(labels)
    print("Over all place marks: " + ", ".join(f"{label} {count}" for label, count in totals.most_common()) + "\n")
    _table(
        ["Marked place", "What it was called"],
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
        ["Detector", "Seconds", "Seconds per thousand words"],
        [
            [name, f"{total:.1f}", f"{1000 * total / words:.2f}"]
            for name in names
            for total in [sum(read.seconds.get(name, 0.0) for read in reads)]
        ],
    )
    print("Each detector read each turn once, on this machine; the model's first call includes loading it.\n")
