"""Measurements of the search for personal data on the corpus references:
what each source and each filter rule adds, what GLiNER does by itself,
what grouping joins, and which turns the longer pause joins.

`tools/corpus.py` has the commands (`sources`, `groups`, `joins`). The
design is in `docs/local/DETECTION-EXPERIMENT.md`.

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
from dataclasses import dataclass

import corpus

# What a source returns is kept under this number; raise it when the
# sources below change, so that old files are not read.
KEPT_FORMAT = 3

# GLiNER is asked once, at the lowest threshold; the higher ones are cut
# from what it returned.
THRESHOLDS = (0.3, 0.4, 0.5, 0.6, 0.7)
TODAY = ("today", 0.5)

# The label prompts GLiNER is tried with. "today" is read from the program.
PROMPTS = {
    "one per category": {
        "человек": "person",
        "организация": "org",
        "место": "place",
        "возраст": "age",
        "дата рождения": "birth",
    },
    "place kinds": {
        "имя человека": "person",
        "фамилия": "person",
        "название организации": "org",
        "учебное заведение": "org",
        "страна": "place:country",
        "регион или область": "place:region",
        "город или населённый пункт": "place:city",
        "район города": "place:district",
        "адрес": "place:address",
        "возраст": "age",
        "дата рождения": "birth",
    },
}

CATEGORIES = ("person", "org", "place")


def _parts() -> dict:
    """The sources, finer than the program's list where one of its entries
    holds things that are decided apart. In the program's order."""

    from alumenans.detection.curated import curated_spans
    from alumenans.detection.patterns import capital_spans, caseless_spans, contact_spans
    from alumenans.detection.spans import false_start_spans, natasha_spans, vocative_name_spans

    def of_category(*categories):
        return lambda text: [span for span in caseless_spans(text) if span["cat"] in categories]

    return {
        "contact": contact_spans,
        "natasha": natasha_spans,
        "false-start": false_start_spans,
        "names": of_category("person"),
        "ages": of_category("age", "birth"),
        "public list": curated_spans,
        "vocative": vocative_name_spans,
        "rule": capital_spans,
    }


PART_NAMES = ("contact", "natasha", "false-start", "names", "ages", "public list", "vocative", "rule")
ALL = PART_NAMES + ("gliner",)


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
    # None: every rule of the program's filter. (): no filter.
    rules: tuple | None = None
    gliner: tuple[str, float] = TODAY
    # As in the program today: a GLiNER finding loses every overlap.
    gliner_weak: bool = True

    def without(self, *parts: str) -> "Setup":
        return Setup(tuple(p for p in self.parts if p not in parts), self.rules, self.gliner, self.gliner_weak)

    def only(self, *parts: str) -> "Setup":
        return Setup(parts, self.rules, self.gliner, self.gliner_weak)

    def unfiltered(self) -> "Setup":
        return Setup(self.parts, (), self.gliner, self.gliner_weak)


_RUNS: dict = {}


def run(read: Read, setup: Setup) -> list[dict]:
    """The findings of the program's search on the case with this setup:
    {"turn", "start", "stop", "cat", "by", "text", "hit"}."""

    key = (read.number, setup)
    if key not in _RUNS:
        _RUNS[key] = _run(read, setup)
    return _RUNS[key]


def _run(read: Read, setup: Setup) -> list[dict]:
    from alumenans.detection import filters, findings
    from alumenans.document.transcript import span_words, word_ranges

    def kept(name):
        return lambda text: [dict(span) for span in read.kept[name][text]]

    def gliner(text):
        prompts, threshold = setup.gliner
        return [
            dict(span, conf="weak" if setup.gliner_weak else "strong")
            for span in read.kept["gliner/" + prompts][text]
            if span["score"] >= threshold
        ]

    rules = filters.RULES if setup.rules is None else setup.rules

    def keep(text, span):
        fragment = text[span["start"] : span["stop"]].strip()
        return bool(fragment) and not any(rule(fragment, span.get("cat")) for rule in rules)

    swapped = {
        "SOURCES": tuple(kept(name) for name in PART_NAMES if name in setup.parts),
        "gliner_spans": gliner,
        "MODEL_STATE": {"gliner": "ready" if "gliner" in setup.parts else "off"},
        "keep_entity_span": keep,
    }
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

    _report_capital_rules(reads, today)
    _report_filter(reads, today)
    _report_gliner(reads)
    _report_combinations(reads)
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


def _report_capital_rules(reads: list[Read], today: Setup) -> None:
    """Each capital-letter pattern by itself. Its spans are computed here:
    patterns are fast and are not kept."""

    from alumenans.detection import patterns

    print("## The capital-letter patterns, one by one, the filter on\n")
    print(
        "\"Marks only the patterns find\" are the marks this pattern finds and the search "
        "without the whole `rule` source does not.\n"
    )
    rows = []
    for index, rule in enumerate(patterns.CAPITAL_RULES, start=1):
        source = patterns._rule_spans([rule], "rule")
        numbers, only, alarms = Counter(), [], []
        for read in reads:
            texts = [turn.text for turn in read.transcript.turns]
            lone = Read(-index * 1000 - read.number, read.transcript, read.marks, read.words,
                        {**read.kept, "rule": {text: source(text) for text in texts}}, {})
            numbers.update(score([lone], today.only("rule")))
            rest = marks_found(read, today.without("rule"))
            only += [
                mark for mark, here, there in zip(read.marks, marks_found(lone, today.only("rule")), rest)
                if here and not there
            ]
            alarms += [finding for finding in run(lone, today.only("rule")) if not finding["hit"]]
        rows.append(
            [index, rule[0], f"`{rule[1].pattern[:60]}`", numbers["findings"], numbers["hits"], len(only),
             numbers["findings"] - numbers["hits"], _wordings(only, 8), _wordings(alarms, 8)]
        )
    _table(
        ["#", "Category", "Pattern (start)", "Findings", "Hits", "Marks only the patterns find", "False alarms",
         "Those marks", "Some false alarms"],
        rows,
    )


def _report_filter(reads: list[Read], today: Setup) -> None:
    from alumenans.detection import filters

    print("## Each filter rule\n")
    print(
        "\"Thrown away\" counts what the sources returned, before overlaps are resolved. "
        "The last four columns compare the whole search with the rule and without it.\n"
    )
    rows, notes = [], []
    for rule in filters.RULES:
        thrown, on_marks = 0, 0
        for read in reads:
            seen = set()
            for name in ALL:
                kept = read.kept["gliner/today" if name == "gliner" else name]
                for place, turn in enumerate(read.transcript.turns):
                    for span in kept[turn.text]:
                        if name == "gliner" and span["score"] < TODAY[1]:
                            continue
                        fragment = turn.text[span["start"] : span["stop"]].strip()
                        key = (place, span["start"], span["stop"], _base(span["cat"]))
                        if key in seen or not fragment or not rule(fragment, span["cat"]):
                            continue
                        seen.add(key)
                        thrown += 1
                        on_marks += any(_overlap(dict(span, turn=place), mark) for mark in read.marks)
        without = Setup(rules=tuple(other for other in filters.RULES if other is not rule))
        lost = [(read, mark) for read in reads for mark in only_marks(read, without, today)]
        removed = [alarm for read in reads for alarm in only_false_alarms(read, without, today)]
        name = rule.__name__.strip("_").replace("_", " ")
        rows.append(
            [name, thrown, on_marks, len(lost), len(removed), _recall(score(reads, without)),
             _precision(score(reads, without))]
        )
        notes.append((name, lost, removed))
    _table(
        ["Rule", "Thrown away", "Of those, on a mark", "Marks the search loses to it", "False alarms it removes",
         "Recall without the rule", "Precision without the rule"],
        rows,
    )
    row = score(reads, today)
    none = score(reads, today.unfiltered())
    print(f"With every rule: recall {_recall(row)}, precision {_precision(row)}.")
    print(f"With no rule: recall {_recall(none)}, precision {_precision(none)}.\n")
    for name, lost, removed in notes:
        print(f"**{name}**\n")
        for read, mark in lost:
            print(f"- loses, case {read.number}, {mark['cat']}: {_context(read, mark)}")
        print(f"\nRemoves ({len(removed)}): {_wordings(removed)}\n")


def _report_gliner(reads: list[Read]) -> None:
    print("## GLiNER by itself\n")
    print("Every other source off. The program's filter on, then off.\n")
    for title, rules in (("filter on", None), ("filter off", ())):
        rows = []
        for prompts in _prompts():
            for threshold in THRESHOLDS:
                setup = Setup(("gliner",), rules, (prompts, threshold), False)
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


# The setups worth a row: a name, the sources, GLiNER's prompts and
# threshold, and whether a GLiNER finding loses overlaps as it does today.
_LEAN = ("one per category", 0.4)
COMBINATIONS = (
    ("Everything (today)", ALL, TODAY, True),
    ("Everything, GLiNER not weak", ALL, TODAY, False),
    ("Everything but GLiNER", PART_NAMES, TODAY, True),
    ("Everything but Natasha and false-start", tuple(p for p in ALL if p not in ("natasha", "false-start")), TODAY, True),
    ("Natasha, contacts", ("natasha", "contact"), TODAY, False),
    ("GLiNER, contacts", ("gliner", "contact"), TODAY, False),
    ("GLiNER, contacts, public list", ("gliner", "contact", "public list"), TODAY, False),
    ("GLiNER, Natasha, contacts", ("gliner", "natasha", "contact"), TODAY, False),
    ("GLiNER, Natasha, contacts, public list", ("gliner", "natasha", "contact", "public list"), TODAY, False),
    ("GLiNER*, contacts", ("gliner", "contact"), _LEAN, False),
    ("GLiNER*, contacts, public list", ("gliner", "contact", "public list"), _LEAN, False),
    ("GLiNER*, contacts, public list, ages", ("gliner", "contact", "public list", "ages"), _LEAN, False),
    ("GLiNER*, Natasha, contacts", ("gliner", "natasha", "contact"), _LEAN, False),
    ("GLiNER*, Natasha, contacts, public list", ("gliner", "natasha", "contact", "public list"), _LEAN, False),
    ("Everything, with GLiNER*", ALL, _LEAN, False),
)


def _report_combinations(reads: list[Read]) -> None:
    print("## Combinations\n")
    print(
        f"GLiNER is today's prompts at {TODAY[1]}; GLiNER* is the \"{_LEAN[0]}\" prompts at {_LEAN[1]}. "
        "\"Lost\" and \"gained\" compare with everything (today), the filter on.\n"
    )
    today = Setup()
    notes = []
    for title, rules in (("filter on", None), ("filter off", ())):
        rows = []
        for name, parts, gliner, weak in COMBINATIONS:
            setup = Setup(parts, rules, gliner, weak)
            numbers = score(reads, setup)
            lost = [(read, mark) for read in reads for mark in only_marks(read, today, setup)]
            gained = sum(len(only_marks(read, setup, today)) for read in reads)
            rows.append(
                [name, numbers["findings"], _recall(numbers), _precision(numbers), numbers["false_alarms"],
                 *(_recall(score(reads, setup, category)) for category in CATEGORIES), len(lost), gained]
            )
            if rules is None:
                notes.append((name, lost))
        print(f"**{title}**\n")
        _table(
            ["Setup", "Findings", "Recall", "Precision", "False alarms",
             *(f"Recall, {category}" for category in CATEGORIES), "Marks lost", "Marks gained"],
            rows,
        )
    print("**Case by case, filter on: marks found of marks / false alarms**\n")
    _table(
        ["Setup", *(f"Case {read.number}" for read in reads)],
        [
            [
                name,
                *(
                    "{marks_found} of {marks} / {false_alarms}".format(**score([read], Setup(parts, None, gliner, weak)))
                    for read in reads
                ),
            ]
            for name, parts, gliner, weak in COMBINATIONS
        ],
    )
    for name, lost in notes[1:]:
        print(f"**{name}: the marks it loses ({len(lost)})**\n")
        _lost(lost)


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
        f"The \"place kinds\" prompts at {TODAY[1]}, GLiNER alone, no filter. For each wording of a place "
        "mark, the labels GLiNER gave the findings that overlap it.\n"
    )
    setup = Setup(("gliner",), (), ("place kinds", TODAY[1]), False)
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


# ---------------------------------------------------------------------------
# `groups`: what joining by sound and by containment bring together
# ---------------------------------------------------------------------------


def report_groups(cases: list[tuple[int, corpus.Case]]) -> None:
    """Groups the marks of each reference with one way of joining off and
    on, and lists the groups that only it brings together."""

    from alumenans import entities
    from alumenans.detection.morphology import lemma_of

    def grouped(mentions, **off):
        with _swapped(entities, off):
            return entities.group_mentions(mentions, lemma=lemma_of)

    untouched = lambda found, *rest: found

    for way, name in (("sound", "_merge_by_sound"), ("containment", "_merge_by_containment")):
        print(f"## Joined by {way} only\n")
        total = 0
        for number, case in cases:
            if not case.reference_path.is_file():
                continue
            _, marks = corpus.parse_marked_reference(case.reference_path.read_text(encoding="utf-8"))
            mentions = [
                {"id": index, "cat": _base(mark["cat"]), "text": mark["text"]}
                for index, mark in enumerate(mark for found in marks for mark in found)
            ]
            apart = {tuple(sorted(group.mentions)): group for group in grouped(mentions, **{name: untouched})}
            lines = []
            for group in grouped(mentions):
                members = set(group.mentions)
                pieces = [piece for ids, piece in apart.items() if members.issuperset(ids)]
                if len(pieces) > 1:
                    lines.append(f"- case {number}, {group.category}: " + "  +  ".join(" / ".join(piece.forms) for piece in pieces))
            total += len(lines)
            print("\n".join(lines) + ("\n" if lines else ""), end="")
        print(f"\n{total} groups.\n")


# ---------------------------------------------------------------------------
# `joins`: the turns the longer pause joins
# ---------------------------------------------------------------------------


def report_joins(cases: list[tuple[int, corpus.Case]]) -> None:
    """The turns of each cached transcript with and without the longer
    wait after an unfinished phrase.

    Turns are already joined at pauses up to the usual one before the rule
    runs, so a longer pause between two words of a cached turn is a place
    where the rule joined two turns. Cutting there gives the turns without
    it; nothing is transcribed again."""

    from alumenans.evaluation import evaluate
    from alumenans.transcription import core

    usual = 1.5
    rows, lines = [], []
    for number, case in cases:
        try:
            transcript = corpus.load_transcript(case)
        except corpus.StageUnavailable:
            continue
        turns = [turn for turn in transcript["turns"] if turn.get("words")]
        cut, joins, left = [], 0, 0
        for turn in turns:
            piece = [turn["words"][0]]
            for word in turn["words"][1:]:
                pause = word["start"] - max(item["end"] for item in piece)
                if pause > usual:
                    joins += 1
                    before = " ".join(item["text"] for item in piece)
                    reason = "mark" if before.rstrip()[-1:] in ",;:—–-" else "word"
                    lines.append(
                        f"- case {number}, {pause:.1f} s, by its last {reason}: "
                        f"…{before[-60:]} ‖ {' '.join(item['text'] for item in turn['words'][len(piece):])[:60]}…"
                    )
                    cut.append(_turn_of(turn, piece))
                    piece = []
                piece.append(word)
            cut.append(_turn_of(turn, piece))
        for first, second in zip(turns, turns[1:]):
            pause = second["start"] - first["end"]
            if first["speaker"] == second["speaker"] and usual < pause <= 6.0:
                left += 1
        numbers = [len(turns), len(cut), joins, left]
        if case.reference_path.is_file():
            reference, _ = corpus.parse_marked_reference(case.reference_path.read_text(encoding="utf-8"))
            numbers += [
                evaluate(reference, dict(transcript, turns=which))["speakers"]["speaker_error_rate"]
                for which in (turns, cut)
            ]
        else:
            numbers += ["n/a", "n/a"]
        rows.append([number, *numbers])
    assert core.merge_transcript_turns.__kwdefaults__["maximum_gap"] == usual
    _table(
        ["Case", "Turns with the rule", "Turns without it", "Joins the rule makes",
         "Pauses of 1.5 to 6 s it leaves", "Speaker error rate with", "Speaker error rate without"],
        rows,
    )
    print("## The joins\n")
    print("\n".join(lines) + "\n")


def _turn_of(turn: dict, words: list[dict]) -> dict:
    return dict(
        turn,
        start=words[0]["start"],
        end=max(word["end"] for word in words),
        text=" ".join(word["text"] for word in words),
        words=words,
    )
