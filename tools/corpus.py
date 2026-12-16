#!/usr/bin/env python3
"""End-to-end test corpus: real recordings, run through the pipeline stage by stage.

A *case* is a folder with one recording and whatever a person has prepared
for it (see tests/corpus/README.md). This module finds cases, runs the
pipeline stages on them, and compares the output with what was accepted
before. tests/test_corpus.py runs the same check as unit tests.

    python tools/corpus.py list
    python tools/corpus.py new my-interview
    python tools/corpus.py transcribe [CASE ...]
    python tools/corpus.py draft [CASE ...]
    python tools/corpus.py reference CASE --study FOLDER
    python tools/corpus.py run [CASE ...]
    python tools/corpus.py accept [CASE ...]
    python tools/corpus.py metrics [CASE ...]
    python tools/corpus.py flags [CASE ...]
    python tools/corpus.py sources [CASE ...]

There is one check: the output of a stage is the accepted one. A stage's
output is kept in the case's expected/ folder once a person accepted it;
an output that differs waits in out/ until it is accepted or the code is
changed back. A difference is something to look at, not necessarily a
regression: the numbers printed with it (error rates against the reference
a person made) say which way it went.
"""

from __future__ import annotations

import argparse
import difflib
import getpass
import itertools
import json
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

CORPUS = REPO / "tests" / "corpus"
MANIFEST = "case.toml"
# The stages, in the order of the pipeline. Each has one input: the
# recording, the accepted transcript, the reference (for the last two).
STAGES = ("transcript", "proofreading", "detection", "grouping")
# Personal data in the reference: {{Мария|person}}. The mark says what the
# fragment is, not whether to mask it: that is the researcher's decision,
# made case by case, and the reference does not record it. A number says
# what it names: {{Мария|person#3}} and {{Маша|person#3}} are one person.
# A place may say its kind: {{Казань|place:city}}.
# The label is what follows the last bar, so a fragment may hold anything.
MARKUP = re.compile(r"\{\{(.*?)\|([a-z_]+)(?::([a-z_]+))?(?:#(\d+))?\}\}")

MANIFEST_TEMPLATE = """\
# One recording of the test corpus. See tests/corpus/README.md.

# The recording, relative to this folder.
audio = "{audio}"

# Language of the recording.
language = "ru"

# Number of people speaking.
speakers = 2
"""


class CorpusError(Exception):
    """Something about a case is missing or inconsistent; the message says what."""


class StageUnavailable(CorpusError):
    """The stage can't run here (no models): skip, don't fail."""


# ---------------------------------------------------------------------------
# Cases
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Case:
    folder: Path
    manifest: dict

    @property
    def name(self) -> str:
        return f"{self.folder.parent.name}/{self.folder.name}"

    @property
    def audio(self) -> Path | None:
        value = str(self.manifest.get("audio") or "").strip()
        return self.folder / value if value else None

    @property
    def speakers(self) -> int:
        return int(self.manifest.get("speakers") or 2)

    @property
    def language(self) -> str:
        return str(self.manifest.get("language") or "ru")

    @property
    def pack(self):
        """What the program knows about the language of the recording."""

        from alumenans import languages

        return languages.get(self.language)

    @property
    def reference_path(self) -> Path:
        return self.folder / "reference.txt"

    @property
    def draft_path(self) -> Path:
        """The reference while no person has checked it. Nothing reads it."""

        return self.folder / "reference.draft.txt"

    def accepted(self, stage: str) -> Path:
        """Where the accepted output of a stage is kept."""

        return self.folder / "expected" / f"{stage}.json"

    def waiting(self, stage: str) -> Path:
        """Where an output is kept while it differs from the accepted one."""

        return self.folder / "out" / f"{stage}.json"


def corpus_roots() -> list[Path]:
    """Where cases live: the private and the public folder of the repository."""

    return [CORPUS / "private", CORPUS / "public"]


def load_case(folder: Path) -> Case:
    manifest_path = Path(folder) / MANIFEST
    try:
        manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise CorpusError(f"Can't read {manifest_path}: {error}") from error
    return Case(Path(folder), manifest)


def discover(roots: list[Path] | None = None) -> list[Case]:
    cases = []
    for root in roots if roots is not None else corpus_roots():
        if not root.is_dir():
            continue
        for folder in sorted(root.iterdir()):
            if (folder / MANIFEST).is_file():
                cases.append(load_case(folder))
    return cases


def select(names: list[str]) -> list[Case]:
    """The cases named; with no name, every case."""

    cases = discover()
    if not names:
        return cases
    chosen = [
        case for case in cases if case.name in names or case.folder.name in names
    ]
    missing = set(names) - {c.name for c in chosen} - {c.folder.name for c in chosen}
    if missing:
        raise CorpusError("No such case: " + ", ".join(sorted(missing)))
    return chosen


# ---------------------------------------------------------------------------
# What a stage reads
# ---------------------------------------------------------------------------


def accepted_transcript(case: Case) -> dict:
    """The machine transcript that was accepted, as the worker wrote it."""

    path = case.accepted("transcript")
    if not path.is_file():
        raise StageUnavailable(
            f"{case.name}: no accepted transcript. Run: python tools/corpus.py transcribe "
            f"{case.folder.name}, then accept"
        )
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("turns"), list):
        raise CorpusError(f"{case.name}: the accepted transcript has no turns.")
    return payload


def read_reference(case: Case):
    """The reference a person made: for the recognition numbers, and the
    marked fragments of each turn."""

    if not case.reference_path.is_file():
        raise StageUnavailable(f"{case.name}: no reference.txt yet.")
    return parse_marked_reference(case.reference_path.read_text(encoding="utf-8"), case.pack)


# ---------------------------------------------------------------------------
# Stages
# ---------------------------------------------------------------------------


def transcribe(case: Case) -> str:
    """The transcript stage: the transcription worker on the recording.
    Slow, so it runs only when asked for. Returns the worker's result as
    it wrote it."""

    from alumenans.paths import child_environment

    audio = case.audio
    if not audio or not audio.is_file():
        raise CorpusError(f"{case.name}: the recording «{case.manifest.get('audio')}» is not in the case folder.")
    output = case.waiting("transcript")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.unlink(missing_ok=True)
    command = [
        sys.executable, "-m", "alumenans.transcription.worker",
        "--language", case.language,
        "transcribe", str(audio),
        "--output", str(output),
        "--speakers", str(case.speakers),
    ]
    # The worker's stdout is its progress protocol; it is of no use here. A
    # pipe, not the null device: the worker reconfigures its stdout, and
    # that fails on /dev/null.
    finished = subprocess.run(command, env=child_environment(), stdout=subprocess.PIPE, check=False)
    if finished.returncode != 0 or not output.is_file():
        raise CorpusError(
            f"{case.name}: transcription failed (exit code {finished.returncode}). "
            f"If the models are missing, run python -m alumenans.models {case.language}."
        )
    return output.read_text(encoding="utf-8")


def _detection_models(language) -> None:
    """The detectors of the language, loaded; refused unless every one of
    them can run here."""

    from alumenans.detection.detectors import Loading

    not_ready = [detector.name for detector in language.detectors if not detector.available]
    if not_ready:
        raise StageUnavailable(
            f"The models of these detectors are not here (python -m alumenans.models {language.code}): "
            + ", ".join(not_ready)
        )
    loading = Loading()
    loading.run(language)
    if loading.error:
        raise StageUnavailable("The detectors did not load: " + loading.error)


def _of_text(turns: list[dict]):
    """A transcript of the turns that have text, and which turns those
    are. Only the text matters here: each turn is one entry, which the
    transcript cuts into words."""

    from alumenans.document.transcript import from_machine_turns

    spoken = [index for index, turn in enumerate(turns) if str(turn.get("text") or "").strip()]
    return from_machine_turns(
        [
            {
                "speaker": turns[index].get("speaker"),
                "words": [{"text": turns[index]["text"], "start": place, "end": place + 1}],
            }
            for place, index in enumerate(spoken)
        ]
    ), spoken


def detect(case: Case, turns: list[dict]) -> dict:
    """Personal-data search over the turns' text, as the app does it: the
    findings, each with the turn it is in and its place in that turn's
    text, and what the program suggests doing with them."""

    from alumenans.detection import findings, groups
    from alumenans.document.interview import Interview
    from alumenans.document.transcript import span_words, word_ranges

    _detection_models(case.pack)
    transcript, spoken = _of_text(turns)
    found = findings.detect(transcript, case.pack)

    def wording(span) -> str:
        return " ".join(word.text for word in span_words(transcript, span))

    listed = []
    for finding in found:
        place, first = transcript.positions[finding.span[0]]
        _, last = transcript.positions[finding.span[1]]
        ranges = word_ranges(transcript.turns[place])
        listed.append(
            {
                "turn": spoken[place],
                "start": ranges[first][0],
                "stop": ranges[last][1],
                "text": wording(finding.span),
                "cat": finding.category,
                "by": "+".join(claim.source for claim in finding.because),
            }
        )
    return {
        "findings": listed,
        "suggestions": [
            {
                "cat": group.category,
                "pseudonym": group.pseudonym,
                "texts": [place.text for place in group.places],
            }
            for group in groups.groups(Interview(transcript=transcript), found, case.pack)
        ],
    }


def checked(case: Case, transcript: dict):
    """The transcript as the app makes it from a transcription result, and
    the flags of the proofreading check on it."""

    from alumenans.document.transcript import from_machine_turns
    from alumenans.lexicon import study_lexicon
    from alumenans.proofreading import check, shown

    made = from_machine_turns(transcript["turns"])
    return made, [shown(flag, made) for flag in check(made, study_lexicon(case.pack))]


def stage_proofreading(case: Case) -> dict:
    """The flags of the proofreading check on the accepted transcript."""

    return {"flags": checked(case, accepted_transcript(case))[1]}


def stage_detection(case: Case) -> dict:
    """The personal-data search on the reference's words. In the app
    anonymization comes after proofreading, so the search never reads what
    the speech model wrote."""

    reference, _ = read_reference(case)
    return detect(case, _reference_turns(reference))


def _reference_turns(reference) -> list[dict]:
    return [
        {"speaker": turn.speaker, "start": turn.start, "text": turn.text}
        for turn in reference.turns
    ]


def stage_grouping(case: Case) -> dict:
    """The groups the program makes of the reference's marks, as when a
    person opens the key and has decided nothing yet: every mark is a
    finding of the mark's category. What the search finds plays no part."""

    from alumenans.detection import groups
    from alumenans.detection.findings import Evidence
    from alumenans.document.interview import Interview
    from alumenans.document.transcript import words_in_range

    reference, marks = read_reference(case)
    transcript, spoken = _of_text(_reference_turns(reference))
    marked = {}
    for place, index in enumerate(spoken):
        turn = transcript.turns[place]
        for mark in marks[index]:
            first, count = words_in_range(turn, mark["start"], mark["stop"])
            span = (turn.words[first].id, turn.words[first + count - 1].id)
            marked[span] = dict(mark, turn=index)
    found = [Evidence(span, ":".join(filter(None, (mark["cat"], mark["kind"]))), groups.HAND) for span, mark in marked.items()]
    return {
        "groups": [
            {
                "cat": group.category,
                "places": [
                    {name: marked[place.span][name] for name in ("turn", "start", "text")}
                    for place in group.places
                ],
            }
            for group in groups.groups(Interview(transcript=transcript), found, case.pack)
        ]
    }


# The stages that are quick enough to run every time. The transcript stage
# is `transcribe`.
QUICK = {
    "proofreading": stage_proofreading,
    "detection": stage_detection,
    "grouping": stage_grouping,
}


def run_stage(case: Case, stage: str) -> str:
    """Runs one of the quick stages and returns its output as canonical JSON text."""

    from alumenans import i18n

    # Messages in the output follow the interface language, which on a
    # developer's machine is whatever they last chose in the app.
    i18n.set_language("en", persist=False)
    return canonical(QUICK[stage](case))


# ---------------------------------------------------------------------------
# Accepted output, and output that waits
# ---------------------------------------------------------------------------


def _rounded(value):
    if isinstance(value, float):
        return round(value, 3)
    if isinstance(value, dict):
        return {str(key): _rounded(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rounded(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted(_rounded(item) for item in value)
    if isinstance(value, Path):
        return value.name
    return value


def canonical(value) -> str:
    """One stable text form, so that a text diff of two outputs is the diff
    of their content: sorted keys, rounded floats, one item per line."""

    return json.dumps(
        _rounded(value), ensure_ascii=False, indent=1, sort_keys=True, default=str
    ) + "\n"


def _lines(stage: str, text: str) -> list[str]:
    """An output as the lines a person compares. A transcript is compared
    by its turns: the detail of each word would drown them."""

    if stage != "transcript":
        return text.splitlines()
    return [
        f"[{_precise_clock(turn.get('start') or 0)}] {turn.get('speaker')}: {turn.get('text')}"
        for turn in json.loads(text)["turns"]
    ]


def difference(stage: str, accepted: str, actual: str, *, limit: int = 80) -> str:
    """A unified diff of two outputs of a stage, cut short: the whole
    output is in the out/ folder."""

    lines = list(
        difflib.unified_diff(
            _lines(stage, accepted), _lines(stage, actual),
            "accepted", "current", lineterm="", n=2,
        )
    )
    if not lines:
        return "The turns read the same; the detail of the words differs."
    if len(lines) > limit:
        lines = lines[:limit] + [f"... and {len(lines) - limit} more lines"]
    return "\n".join(lines)


def settle(case: Case, stage: str, actual: str) -> str | None:
    """Compares an output with the accepted one. None when they are the
    same; then nothing is left in out/. Otherwise the output waits in out/,
    and what differs is returned."""

    waiting = case.waiting(stage)
    accepted = case.accepted(stage)
    if accepted.is_file() and accepted.read_text(encoding="utf-8") == actual:
        waiting.unlink(missing_ok=True)
        return None
    waiting.parent.mkdir(parents=True, exist_ok=True)
    waiting.write_text(actual, encoding="utf-8")
    if not accepted.is_file():
        return "Nothing is accepted yet."
    return difference(stage, accepted.read_text(encoding="utf-8"), actual)


def accept(case: Case) -> list[str]:
    """Every output that waits in out/ becomes the accepted one. Returns
    the stages it was done for."""

    moved = []
    for stage in STAGES:
        waiting = case.waiting(stage)
        if waiting.is_file():
            case.accepted(stage).parent.mkdir(parents=True, exist_ok=True)
            waiting.replace(case.accepted(stage))
            moved.append(stage)
    return moved


# ---------------------------------------------------------------------------
# The reference a person makes, and the metrics against it
# ---------------------------------------------------------------------------


def strip_markup(text: str) -> tuple[str, list[dict]]:
    """Removes {{fragment|category}} marks; returns the clean text and where
    each marked fragment sits in it, with the kind and the number of what
    it names if the mark has them."""

    clean: list[str] = []
    marks: list[dict] = []
    position = 0
    last = 0
    for match in MARKUP.finditer(text):
        before = text[last:match.start()]
        clean.append(before)
        position += len(before)
        fragment = match.group(1)
        marks.append(
            {
                "start": position,
                "stop": position + len(fragment),
                "cat": match.group(2),
                "kind": match.group(3),
                "entity": match.group(4) and int(match.group(4)),
                "text": fragment,
            }
        )
        clean.append(fragment)
        position += len(fragment)
        last = match.end()
    clean.append(text[last:])
    return "".join(clean), marks


def parse_marked_reference(text: str, language):
    """Reads reference.txt: a timecoded transcript corrected by a person,
    with the personal data marked in place.

    Returns the reference for the recognition metrics and, per turn, the
    marked fragments."""

    from alumenans.evaluation import Reference, ReferenceTurn, parse_reference

    marked = parse_reference(text, language)
    turns = []
    marks = []
    for turn in marked.turns:
        clean, found = strip_markup(turn.text)
        turns.append(ReferenceTurn(turn.start, turn.speaker, clean))
        marks.append(found)
    return Reference(tuple(turns), marked.end), marks


def draft_reference(case: Case, *, mark: bool = True) -> str:
    """A starting point for the reference: the accepted transcript in the
    reference format, with the detector's findings already marked. A person
    then corrects the words, the speakers and the marks by ear and by eye."""

    turns = [
        turn for turn in accepted_transcript(case)["turns"]
        if str(turn.get("text") or "").strip()
    ]
    found: list[dict] = []
    if mark:
        try:
            found = detect(case, turns)["findings"]
        except StageUnavailable:
            found = []
    speaker = case.pack.default_pseudonyms["speaker"]
    lines = []
    for index, turn in enumerate(turns):
        # As the transcript holds it: words with single spaces between.
        text = " ".join(str(turn["text"]).split())
        inside = [finding for finding in found if finding["turn"] == index]
        for finding in sorted(inside, key=lambda finding: finding["start"], reverse=True):
            low, high = finding["start"], finding["stop"]
            text = f"{text[:low]}{{{{{text[low:high]}|{finding['cat']}}}}}{text[high:]}"
        lines.append(f"[{_precise_clock(turn.get('start') or 0)}] {speaker} {turn.get('speaker') or 1}: {text}")
    end = max((float(turn.get("end") or 0) for turn in turns), default=0.0)
    lines.append(f"[{_precise_clock(end + 0.1)}]")
    return "\n".join(lines) + "\n"


def marked_reference(interview, language) -> str:
    """An interview as reference.txt: the text as the person left it, each
    mention marked with its entity's category, kind and number. Whether the
    entity is masked makes no difference, as it makes none in the reference."""

    from alumenans import rendering
    from alumenans.document.transcript import span_words
    from alumenans.text import bare

    transcript = interview.transcript
    marked = {}
    for mention in interview.mentions:
        text = " ".join(word.text for word in span_words(transcript, mention.span))
        # The mark goes around the words, inside the punctuation at their edges.
        core = bare(text)
        start = text.find(core)
        category = interview.entities[mention.entity].category
        marked[mention.span] = (
            f"{text[:start]}{{{{{core}|{category}#{mention.entity}}}}}{text[start + len(core):]}"
        )
    speaker = language.default_pseudonyms["speaker"]
    lines = [
        f"[{_precise_clock(turn.start)}] {speaker} {turn.speaker}: {rendering.turn_text(turn, marked)}"
        for turn in transcript.turns
    ]
    end = max((turn.end for turn in transcript.turns), default=0.0)
    lines.append(f"[{_precise_clock(end + 0.1)}]")
    return "\n".join(lines) + "\n"


def study_reference(case: Case, study: Path, password: str) -> str:
    """reference.txt from the case's recording as it was corrected in the
    app: the interview file that the app keeps in the study folder."""

    from alumenans.storage import cipher
    from alumenans.storage.interview_store import (
        InterviewFileError,
        InterviewStore,
        interview_path_for,
    )

    if not case.audio:
        raise CorpusError(f"{case.name}: case.toml names no recording.")
    path = interview_path_for(case.audio, study)
    if not path.is_file():
        raise CorpusError(
            f"{case.name}: no interview file {path}. "
            f"Open {case.audio.name} in the app with this study folder first."
        )
    try:
        store = InterviewStore(path, cipher.StudySecret.for_file(path, password))
        try:
            interview = store.load()
        finally:
            store.close()
    except (cipher.CipherError, InterviewFileError) as error:
        raise CorpusError(f"{case.name}: {error}") from error
    if interview is None:
        raise CorpusError(f"{case.name}: {path} holds no transcript yet.")
    return marked_reference(interview, case.pack)


def _precise_clock(seconds: float) -> str:
    value = max(0.0, float(seconds))
    hours, rest = divmod(value, 3600)
    minutes, rest = divmod(rest, 60)
    stamp = f"{int(minutes):02d}:{rest:04.1f}"
    return f"{int(hours):02d}:{stamp}" if hours else stamp


def _overlaps(first: dict, second: dict) -> bool:
    return first["start"] < second["stop"] and first["stop"] > second["start"]


def recognition_numbers(transcript: dict, reference, language) -> dict:
    """How far a machine transcript is from the reference."""

    from alumenans.evaluation import evaluate

    report = evaluate(reference, transcript, language)
    return {
        "wer": report["recognition"]["wer"],
        "speaker_error_rate": report["speakers"]["speaker_error_rate"],
    }


def flag_counts(transcript: dict, flags: list[dict], reference, language) -> dict:
    """How the flags sit on the words the reference corrects, and how the
    speech model's confidence goes with being wrong. A word of the
    transcript is wrong when the reference has another word in its place,
    or none."""

    from alumenans.document.transcript import from_machine_turns
    from alumenans.evaluation import confidence_bands, flag_quality, wrong_words

    made = from_machine_turns(transcript["turns"])
    # The same window as the word error rate: the turns that begin before
    # the reference ends.
    words = [word for turn in made.turns if turn.start < reference.end for word in turn.words]
    wrong = wrong_words(
        " ".join(turn.text for turn in reference.turns), [word.text for word in words], language
    )
    place = {word.id: index for index, word in enumerate(words)}
    spans = [flag["span"] for flag in flags if flag["span"][0] in place]
    return {
        **flag_quality(wrong, [range(place[first], place[last] + 1) for first, last in spans]),
        "confidence": confidence_bands([word.confidence for word in words], wrong),
    }


def flag_numbers(transcript: dict, flags: list[dict], reference, language) -> dict:
    """The share of the flags that are on a wrong word, and the share of
    the wrong words that have a flag. A share of nothing is left out."""

    counts = flag_counts(transcript, flags, reference, language)
    result = {}
    if counts["flags"]:
        result["flag_precision"] = round(counts["flags_on_wrong_words"] / counts["flags"], 4)
    if counts["wrong_words"]:
        result["flag_recall"] = round(counts["wrong_words_with_a_flag"] / counts["wrong_words"], 4)
    return result


def detection_numbers(found: list[dict], marks: list[list[dict]]) -> dict:
    """How the findings of the search on the reference's words meet its
    marks. Every finding counts, whether the program suggests masking it
    or leaving it: finding it is the program's job, deciding is not."""

    from alumenans.evaluation import anonymization_scores

    if not any(marks):
        return {}
    # Places inside a turn become places in one line of numbers, the turns
    # far apart, so that marks and findings of different turns never meet.
    apart = 1_000_000
    found = [
        dict(
            finding,
            start=finding["turn"] * apart + finding["start"],
            stop=finding["turn"] * apart + finding["stop"],
            cat=finding["cat"].split(":")[0],
        )
        for finding in found
    ]
    gold = [
        dict(mark, start=index * apart + mark["start"], stop=index * apart + mark["stop"])
        for index, turn_marks in enumerate(marks)
        for mark in turn_marks
    ]
    scores = anonymization_scores(
        [(mark["start"], mark["stop"]) for mark in gold],
        [(span["start"], span["stop"]) for span in found],
    )
    # Of the fragments that were found, how many got the right category.
    hits = [
        (mark, [span for span in found if _overlaps(span, mark)]) for mark in gold
    ]
    hits = [(mark, spans) for mark, spans in hits if spans]
    right = sum(
        1 for mark, spans in hits if any(span.get("cat") == mark["cat"] for span in spans)
    )
    return {
        "detection_recall": scores["recall"],
        "detection_precision": scores["precision"],
        "category_accuracy": round(right / len(hits), 4) if hits else 0.0,
    }


def grouping_numbers(groups: list[dict], marks: list[list[dict]]) -> dict:
    """How the program's groups of the marks meet the reference's, counted
    in pairs of marks: the share of the pairs the program put together
    that name one thing, and the share of the pairs that name one thing
    that it put together. Only marks with a number count; a share of
    nothing is left out."""

    gold = {
        (index, mark["start"]): mark["entity"]
        for index, turn_marks in enumerate(marks)
        for mark in turn_marks
        if mark["entity"] is not None
    }
    made = {
        (place["turn"], place["start"]): number
        for number, group in enumerate(groups)
        for place in group["places"]
    }
    pairs = list(itertools.combinations(sorted(gold.keys() & made.keys()), 2))
    together = {pair for pair in pairs if made[pair[0]] == made[pair[1]]}
    one_thing = {pair for pair in pairs if gold[pair[0]] == gold[pair[1]]}
    result = {}
    if together:
        result["grouping_precision"] = round(len(together & one_thing) / len(together), 4)
    if one_thing:
        result["grouping_recall"] = round(len(together & one_thing) / len(one_thing), 4)
    return result


def numbers(case: Case, stage: str, output: str) -> dict:
    """The numbers of one output of a stage, measured against the
    reference: name -> value. They are computed whenever they are wanted
    and kept nowhere. Empty while the case has no reference."""

    try:
        reference, marks = read_reference(case)
        if stage == "transcript":
            return recognition_numbers(json.loads(output), reference, case.pack)
        if stage == "proofreading":
            return flag_numbers(
                accepted_transcript(case), json.loads(output)["flags"], reference, case.pack
            )
        if stage == "detection":
            return detection_numbers(json.loads(output)["findings"], marks)
        return grouping_numbers(json.loads(output)["groups"], marks)
    except StageUnavailable:
        return {}


def metrics(case: Case) -> dict:
    """The numbers of everything that is accepted for a case."""

    result = {}
    for stage in STAGES:
        if case.accepted(stage).is_file():
            result.update(numbers(case, stage, case.accepted(stage).read_text(encoding="utf-8")))
    return result


def moved(case: Case, stage: str, actual: str) -> list[str]:
    """The numbers of an output next to those of the accepted one, each on
    a line; only the numbers that are not the same."""

    accepted = case.accepted(stage)
    before = numbers(case, stage, accepted.read_text(encoding="utf-8")) if accepted.is_file() else {}
    now = numbers(case, stage, actual)
    return [
        f"{name}: {before.get(name, 'none')} -> {now.get(name, 'none')}"
        for name in sorted({*before, *now})
        if before.get(name) != now.get(name)
    ]


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def _report(case: Case, stage: str, actual: str) -> bool:
    """Prints how an output stands to the accepted one. True when it differs."""

    diff = settle(case, stage, actual)
    if diff is None:
        print(f"  {stage}: unchanged")
        return False
    print(f"  {stage}: CHANGED (full output: {case.waiting(stage)})")
    print("\n".join("    " + line for line in [*diff.splitlines(), *moved(case, stage, actual)]))
    return True


def _state(case: Case) -> str:
    audio = case.audio
    reference = (
        "present" if case.reference_path.is_file()
        else "draft" if case.draft_path.is_file()
        else "none"
    )

    def stages(where) -> str:
        return ", ".join(stage for stage in STAGES if where(stage).is_file()) or "none"

    return "; ".join(
        [
            "recording " + ("present" if audio and audio.is_file() else "ABSENT"),
            "reference " + reference,
            "accepted " + stages(case.accepted),
            "waiting " + stages(case.waiting),
        ]
    )


def command_list(arguments) -> int:
    cases = discover()
    if not cases:
        print("No cases. Create one with: python tools/corpus.py new NAME")
        return 0
    for case in cases:
        print(f"{case.name}: {_state(case)}")
    return 0


def command_new(arguments) -> int:
    folder = CORPUS / ("public" if arguments.public else "private") / arguments.name
    if folder.exists():
        raise CorpusError(f"{folder} already exists.")
    folder.mkdir(parents=True)
    (folder / MANIFEST).write_text(
        MANIFEST_TEMPLATE.format(audio="recording.m4a"), encoding="utf-8"
    )
    print(f"Created {folder}")
    print("Put the recording there and set its file name in case.toml.")
    return 0


def command_transcribe(arguments) -> int:
    changed = 0
    for case in select(arguments.cases):
        print(f"{case.name}: transcribing, this takes a while...", flush=True)
        changed += _report(case, "transcript", transcribe(case))
    return 1 if changed else 0


def command_draft(arguments) -> int:
    for case in select(arguments.cases):
        if case.reference_path.exists() or case.draft_path.exists():
            print(f"{case.name}: there is a reference already, left as it is")
            continue
        try:
            text = draft_reference(case)
        except StageUnavailable as reason:
            print(f"{case.name}: skipped. {reason}")
            continue
        case.draft_path.write_text(text, encoding="utf-8")
        print(f"{case.name}: wrote {case.draft_path}. Correct it and rename it to reference.txt.")
    return 0


def command_reference(arguments) -> int:
    (case,) = select([arguments.case])
    password = getpass.getpass("Study password: ")
    case.reference_path.write_text(
        study_reference(case, arguments.study, password), encoding="utf-8"
    )
    print(f"{case.name}: wrote {case.reference_path}")
    return 0


def command_run(arguments) -> int:
    for case in select(arguments.cases):
        print(case.name)
        for stage in arguments.stage or list(QUICK):
            try:
                _report(case, stage, run_stage(case, stage))
            except StageUnavailable as reason:
                print(f"  {stage}: skipped. {reason}")
    waiting = [
        case.name for case in select(arguments.cases)
        if any(case.waiting(stage).is_file() for stage in STAGES)
    ]
    return 1 if waiting else 0


def command_accept(arguments) -> int:
    for case in select(arguments.cases):
        done = accept(case)
        print(f"{case.name}: " + ("accepted " + ", ".join(done) if done else "nothing waits"))
        if "transcript" in done:
            print("  The flags were made on the transcript before this one: run again.")
    return 0


def command_metrics(arguments) -> int:
    for case in select(arguments.cases):
        print(case.name)
        for name, value in sorted(metrics(case).items()):
            print(f"  {name}: {value}")
    return 0


def command_flags(arguments) -> int:
    """How the accepted flags of each case, and of all together, sit on
    the words the reference corrects, as a table."""

    total: dict = {}
    rows = []
    for case in select(arguments.cases):
        try:
            reference, _ = read_reference(case)
            if not case.accepted("proofreading").is_file():
                raise StageUnavailable(f"{case.name}: no accepted flags yet.")
            counts = flag_counts(
                accepted_transcript(case),
                json.loads(case.accepted("proofreading").read_text(encoding="utf-8"))["flags"],
                reference,
                case.pack,
            )
        except StageUnavailable as reason:
            print(f"{case.name}: skipped. {reason}")
            continue
        bands = counts.pop("confidence")
        rows.append((case.folder.name, counts))
        for name, value in counts.items():
            total[name] = total.get(name, 0) + value
        for band, sums in zip(bands, total.setdefault("confidence", [dict(band, words=0, wrong=0) for band in bands])):
            sums["words"] += band["words"]
            sums["wrong"] += band["wrong"]
    if not rows:
        return 0
    bands = total.pop("confidence")
    rows.append(("all", total))

    def share(part: int, whole: int) -> str:
        return f"{part} of {whole} ({100 * part / whole:.0f}%)" if whole else f"{part} of 0"

    print("| Case | Words | Wrong words | Flags on wrong words | Wrong words with a flag |")
    print("|---|---|---|---|---|")
    for name, counts in rows:
        print(
            f"| {name} | {counts['words']} | {counts['wrong_words']} "
            f"| {share(counts['flags_on_wrong_words'], counts['flags'])} "
            f"| {share(counts['wrong_words_with_a_flag'], counts['wrong_words'])} |"
        )
    print()
    print("| Confidence, all cases | Words | Wrong |")
    print("|---|---|---|")
    for band, following in zip(bands, [*bands[1:], None]):
        label = f"{band['from']} to {following['from']}" if following else f"{band['from']} and over"
        print(f"| {label} | {band['words']} | {share(band['wrong'], band['words'])} |")
    return 0


def command_sources(arguments) -> int:
    """The measurements of `corpus_sources`, as Markdown. Cases are printed
    by number, in the order of `list`."""

    # This file under its own name, also when it runs as a script.
    sys.modules.setdefault("corpus", sys.modules[__name__])
    import corpus_sources

    chosen = select(arguments.cases)
    numbered = [(number, case) for number, case in enumerate(discover(), start=1) if case in chosen]
    corpus_sources.report_sources(numbered)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="End-to-end test corpus")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("list", help="show the cases and what each one has").set_defaults(
        run=command_list
    )

    new = commands.add_parser("new", help="create an empty case folder")
    new.add_argument("name")
    new.add_argument("--public", action="store_true", help="in the committed part of the corpus")
    new.set_defaults(run=command_new)

    transcribe_ = commands.add_parser(
        "transcribe", help="run speech recognition and show what changed since the accepted transcript"
    )
    transcribe_.add_argument("cases", nargs="*")
    transcribe_.set_defaults(run=command_transcribe)

    draft = commands.add_parser(
        "draft", help="write reference.draft.txt from the accepted transcript, to correct by hand"
    )
    draft.add_argument("cases", nargs="*")
    draft.set_defaults(run=command_draft)

    reference = commands.add_parser(
        "reference", help="write reference.txt from the interview as corrected in the app"
    )
    reference.add_argument("case")
    reference.add_argument(
        "--study", type=Path, required=True, help="the study folder the app keeps the interview in"
    )
    reference.set_defaults(run=command_reference)

    run = commands.add_parser(
        "run", help="run the stages and show what changed since the accepted output"
    )
    run.add_argument("cases", nargs="*")
    run.add_argument("--stage", action="append", choices=list(QUICK))
    run.set_defaults(run=command_run)

    accept_ = commands.add_parser("accept", help="what waits in out/ becomes the accepted output")
    accept_.add_argument("cases", nargs="*")
    accept_.set_defaults(run=command_accept)

    metrics_ = commands.add_parser("metrics", help="the numbers of the accepted output against the reference")
    metrics_.add_argument("cases", nargs="*")
    metrics_.set_defaults(run=command_metrics)

    flags = commands.add_parser(
        "flags", help="how well the proofreading flags point at the wrong words"
    )
    flags.add_argument("cases", nargs="*")
    flags.set_defaults(run=command_flags)

    sources = commands.add_parser(
        "sources", help="what each source of the personal-data search adds, and its filter"
    )
    sources.add_argument("cases", nargs="*")
    sources.set_defaults(run=command_sources)
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    try:
        return arguments.run(arguments)
    except CorpusError as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
