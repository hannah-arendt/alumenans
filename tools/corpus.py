#!/usr/bin/env python3
"""End-to-end test corpus: real recordings, run through the pipeline stage by stage.

A *case* is a folder with one recording and whatever a person has prepared
for it (see tests/corpus/README.md). This module finds cases, runs the
pipeline stages on them, and compares the output with what was accepted
before. tests/test_corpus.py runs the same checks as unit tests.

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

Two kinds of check, on purpose:

* snapshots detect change: the full output of a stage is compared with the
  last accepted one. A difference is something to look at and then accept,
  not necessarily a regression;
* metrics judge quality: error rates against a reference made by a person,
  compared with the recorded baseline.
"""

from __future__ import annotations

import argparse
import datetime
import difflib
import getpass
import hashlib
import json
import os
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
# Metrics where a smaller number is better; for all the others bigger is better.
LOWER_IS_BETTER = frozenset({"wer", "speaker_error_rate"})
DEFAULT_MARGIN = 0.01
# Personal data in the reference: {{person:Мария}}. The mark says what the
# fragment is, not whether to mask it: that is the researcher's decision,
# made case by case, and the reference does not record it.
MARKUP = re.compile(r"\{\{([a-z_]+):(.*?)\}\}")

MANIFEST_TEMPLATE = """\
# One recording of the test corpus. See tests/corpus/README.md.

# The recording, relative to this folder.
audio = "{audio}"

# Language of the recording.
language = "ru"

# Number of people speaking.
speakers = 2

# The reference is not checked by a person yet. Such a case is left out of
# the tests and of every command that is not given its name. Delete this
# line when the reference is checked.
draft = true

# Optional: the researcher's notes, as a text file.
# notes = "notes.txt"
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
    def draft(self) -> bool:
        """Whether the reference is still to be checked by a person."""

        return bool(self.manifest.get("draft"))

    @property
    def margin(self) -> float:
        return float(self.manifest.get("margin", DEFAULT_MARGIN))

    def _text(self, key: str) -> str:
        value = str(self.manifest.get(key) or "").strip()
        if not value:
            return ""
        path = self.folder / value
        if not path.is_file():
            raise CorpusError(f"{self.name}: {key} file «{value}» is not in the case folder.")
        return path.read_text(encoding="utf-8")

    @property
    def notes(self) -> str:
        return self._text("notes")

    @property
    def transcript_path(self) -> Path:
        return self.folder / "cache" / "transcript.json"

    @property
    def transcript_meta_path(self) -> Path:
        return self.folder / "cache" / "transcript.meta.json"

    @property
    def reference_path(self) -> Path:
        return self.folder / "reference.txt"

    @property
    def baseline_path(self) -> Path:
        return self.folder / "expected" / "baseline.json"

    def snapshot_path(self, stage: str) -> Path:
        return self.folder / "expected" / f"{stage}.json"

    def output_path(self, stage: str) -> Path:
        return self.folder / "out" / f"{stage}.json"


def corpus_roots() -> list[Path]:
    """Where cases live: the private and public folders of the repository,
    plus any folders named in ALUMENANS_CORPUS."""

    roots = [CORPUS / "private", CORPUS / "public"]
    for extra in os.environ.get("ALUMENANS_CORPUS", "").split(os.pathsep):
        if extra.strip():
            roots.append(Path(extra.strip()))
    return roots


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
    """The cases named; with no name, every case that is not a draft."""

    cases = discover()
    if not names:
        return [case for case in cases if not case.draft]
    chosen = [
        case for case in cases if case.name in names or case.folder.name in names
    ]
    missing = set(names) - {c.name for c in chosen} - {c.folder.name for c in chosen}
    if missing:
        raise CorpusError("No such case: " + ", ".join(sorted(missing)))
    return chosen


# ---------------------------------------------------------------------------
# Transcription: slow, so it runs once and is cached in the case folder
# ---------------------------------------------------------------------------


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def cache_status(case: Case) -> str:
    """«ok», «missing», or «stale»: the recording or the number of speakers
    has changed since the transcript was made. When the recording itself is
    absent (only its transcript was shared), the cache is taken on trust."""

    if not case.transcript_path.is_file():
        return "missing"
    try:
        meta = json.loads(case.transcript_meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "stale"
    if meta.get("speakers") != case.speakers:
        return "stale"
    audio = case.audio
    if audio and audio.is_file() and meta.get("audio_sha256") != file_digest(audio):
        return "stale"
    return "ok"


def find_models() -> Path | None:
    """The speech models are large; reuse the ones an installed copy of the
    app has already downloaded when this checkout has none of its own."""

    from alumenans.transcription.worker import DEFAULT_MODELS

    candidates = [
        os.environ.get("ALUMENANS_MODELS"),
        DEFAULT_MODELS,
        Path.home() / "Library" / "Application Support" / "ALumenans" / "models" / "transcriber",
        Path.home() / ".alumenans" / "models" / "transcriber",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_dir():
            return Path(candidate)
    return None


def transcribe(case: Case, *, models: Path | None = None, force: bool = False) -> bool:
    """Runs the transcription worker on the recording. Returns False when
    the cached transcript was still good and nothing was done."""

    from alumenans import __version__
    from alumenans.paths import child_environment

    if not force and cache_status(case) == "ok":
        return False
    audio = case.audio
    if not audio or not audio.is_file():
        raise CorpusError(f"{case.name}: the recording «{case.manifest.get('audio')}» is not in the case folder.")
    models = models or find_models()
    case.transcript_path.parent.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-m", "alumenans.transcription.worker"]
    if models:
        command += ["--models", str(models)]
    command += [
        "transcribe", str(audio),
        "--output", str(case.transcript_path),
        "--speakers", str(case.speakers),
    ]
    # The worker's stdout is its progress protocol; it is of no use here. A
    # pipe, not the null device: the worker reconfigures its stdout, and
    # that fails on /dev/null.
    finished = subprocess.run(
        command, env=child_environment(), stdout=subprocess.PIPE, check=False
    )
    if finished.returncode != 0 or not case.transcript_path.is_file():
        raise CorpusError(
            f"{case.name}: transcription failed (exit code {finished.returncode}). "
            "If the models are missing, run the app once or pass --models."
        )
    meta = {
        "audio_sha256": file_digest(audio),
        "speakers": case.speakers,
        "app_version": __version__,
        "created": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    case.transcript_meta_path.write_text(
        json.dumps(meta, indent=1) + "\n", encoding="utf-8"
    )
    return True


def load_transcript(case: Case) -> dict:
    status = cache_status(case)
    if status == "missing":
        raise StageUnavailable(
            f"{case.name}: no cached transcript. Run: python tools/corpus.py transcribe {case.folder.name}"
        )
    if status == "stale":
        raise CorpusError(
            f"{case.name}: the cached transcript doesn't match the recording or "
            f"case.toml. Run: python tools/corpus.py transcribe {case.folder.name}"
        )
    payload = json.loads(case.transcript_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("turns"), list):
        raise CorpusError(f"{case.name}: the cached transcript has no turns.")
    return payload


# ---------------------------------------------------------------------------
# Stages
# ---------------------------------------------------------------------------


def _reset_shared_state(case: Case) -> None:
    """The analysis code keeps the open recording in a module global. A
    stage must not see what the previous case left there."""

    from alumenans.current_audio import AUDIO_STATE

    AUDIO_STATE["paths"] = [case.audio] if case.audio else []


def _detection_models() -> dict:
    from alumenans.detection.models import MODEL_STATE, warmup

    if MODEL_STATE.get("setup") != "done":
        warmup()
    state = {key: MODEL_STATE.get(key) for key in ("natasha", "gliner")}
    not_ready = [name for name, value in state.items() if value != "ready"]
    if not_ready:
        raise StageUnavailable(
            "Anonymization models are not installed here: " + ", ".join(not_ready)
        )
    return state


def detect(case: Case, turns: list[dict]) -> dict:
    """Personal-data search over the turns' text, as the app does it: the
    findings, each with the turn it is in and its place in that turn's
    text, and what the program suggests doing with them."""

    from alumenans.detection import findings, suggestions
    from alumenans.document.interview import Interview
    from alumenans.document.transcript import from_machine_turns, span_words, word_ranges

    models = _detection_models()
    _reset_shared_state(case)
    # Only the text matters here: each turn is one entry, which the
    # transcript cuts into words.
    spoken = [index for index, turn in enumerate(turns) if str(turn.get("text") or "").strip()]
    transcript = from_machine_turns(
        [
            {
                "speaker": turns[index].get("speaker"),
                "words": [{"text": turns[index]["text"], "start": place, "end": place + 1}],
            }
            for place, index in enumerate(spoken)
        ]
    )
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
        "models": models,
        "findings": listed,
        "suggestions": [
            {
                "cat": suggestion.category,
                "pseudonym": suggestion.pseudonym,
                "texts": [wording(span) for span in suggestion.spans],
            }
            for suggestion in suggestions.suggestions(Interview(transcript=transcript), found, case.pack)
        ],
    }


def stage_transcript(case: Case, transcript: dict) -> dict:
    """What the speech stage produced, without the per-word timing."""

    turns = [
        {
            "speaker": turn.get("speaker"),
            "start": turn.get("start"),
            "end": turn.get("end"),
            "text": turn.get("text"),
            "words": len(turn.get("words") or []),
        }
        for turn in transcript["turns"]
    ]
    rest = {key: value for key, value in transcript.items() if key != "turns"}
    return {"turns": turns, "other": rest}


def checked(case: Case, transcript: dict):
    """The transcript as the app makes it from a transcription result, and
    the flags of the proofreading check on it."""

    from alumenans.document.transcript import from_machine_turns
    from alumenans.lexicon import study_lexicon
    from alumenans.proofreading import check, shown

    _reset_shared_state(case)
    made = from_machine_turns(transcript["turns"])
    return made, [shown(flag, made) for flag in check(made, study_lexicon(case.pack))]


def stage_proofreading(case: Case, transcript: dict) -> dict:
    return {"flags": checked(case, transcript)[1]}


def stage_flag_quality(case: Case, transcript: dict) -> dict:
    """How well the flags point at the words the reference corrects, and
    how the speech model's confidence goes with being wrong."""

    from alumenans.evaluation import confidence_bands, flag_quality, wrong_words

    if not case.reference_path.is_file():
        raise StageUnavailable(f"{case.name}: no reference.txt yet.")
    reference, _ = parse_marked_reference(
        case.reference_path.read_text(encoding="utf-8")
    )
    made, flags = checked(case, transcript)
    # The same window as the word error rate: the turns that begin before
    # the reference ends.
    words = [
        word for turn in made.turns if turn.start < reference.end for word in turn.words
    ]
    wrong = wrong_words(
        " ".join(turn.text for turn in reference.turns), [word.text for word in words], case.pack
    )
    place = {word.id: index for index, word in enumerate(words)}
    spans = [flag["span"] for flag in flags if flag["span"][0] in place]
    return {
        **flag_quality(wrong, [range(place[first], place[last] + 1) for first, last in spans]),
        "confidence": confidence_bands([word.confidence for word in words], wrong),
    }


def stage_detection(case: Case, transcript: dict) -> dict:
    return detect(case, transcript["turns"])


STAGES = {
    "transcript": stage_transcript,
    "proofreading": stage_proofreading,
    "flag_quality": stage_flag_quality,
    "detection": stage_detection,
}


def run_stage(case: Case, stage: str, transcript: dict | None = None) -> str:
    """Runs one stage and returns its output as canonical JSON text."""

    from alumenans import i18n

    if transcript is None:
        transcript = load_transcript(case)
    # Messages in the output follow the interface language, which on a
    # developer's machine is whatever they last chose in the app.
    i18n.set_language("en", persist=False)
    return canonical(STAGES[stage](case, transcript))


# ---------------------------------------------------------------------------
# Snapshots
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


def snapshot_diff(expected: str, actual: str, *, limit: int = 80) -> str:
    """A unified diff, cut short: the whole of it is in the out/ folder."""

    lines = list(
        difflib.unified_diff(
            expected.splitlines(), actual.splitlines(),
            "accepted", "current", lineterm="", n=2,
        )
    )
    if len(lines) > limit:
        lines = lines[:limit] + [f"... and {len(lines) - limit} more lines"]
    return "\n".join(lines)


def compare_snapshot(case: Case, stage: str, actual: str) -> str | None:
    """None when the output matches the accepted snapshot, otherwise the
    diff. The current output is kept in out/ either way."""

    output = case.output_path(stage)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(actual, encoding="utf-8")
    path = case.snapshot_path(stage)
    if not path.is_file():
        raise StageUnavailable(
            f"{case.name}: no accepted snapshot of «{stage}» yet. "
            f"Look at {output} and run: python tools/corpus.py accept {case.folder.name}"
        )
    expected = path.read_text(encoding="utf-8")
    return None if expected == actual else snapshot_diff(expected, actual)


def accept_snapshot(case: Case, stage: str, actual: str) -> bool:
    path = case.snapshot_path(stage)
    if path.is_file() and path.read_text(encoding="utf-8") == actual:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(actual, encoding="utf-8")
    return True


# ---------------------------------------------------------------------------
# The reference a person makes, and the metrics against it
# ---------------------------------------------------------------------------


def strip_markup(text: str) -> tuple[str, list[dict]]:
    """Removes {{category:fragment}} marks; returns the clean text and where
    each marked fragment sits in it."""

    clean: list[str] = []
    marks: list[dict] = []
    position = 0
    last = 0
    for match in MARKUP.finditer(text):
        before = text[last:match.start()]
        clean.append(before)
        position += len(before)
        fragment = match.group(2)
        marks.append(
            {
                "start": position,
                "stop": position + len(fragment),
                "cat": match.group(1),
                "text": fragment,
            }
        )
        clean.append(fragment)
        position += len(fragment)
        last = match.end()
    clean.append(text[last:])
    return "".join(clean), marks


def parse_marked_reference(text: str):
    """Reads reference.txt: a timecoded transcript corrected by a person,
    with the personal data marked in place.

    Returns the reference for the recognition metrics and, per turn, the
    marked fragments."""

    from alumenans.evaluation import Reference, ReferenceTurn, parse_reference

    marked = parse_reference(text)
    turns = []
    marks = []
    for turn in marked.turns:
        clean, found = strip_markup(turn.text)
        turns.append(ReferenceTurn(turn.start, turn.speaker, clean))
        marks.append(found)
    return Reference(tuple(turns), marked.end), marks


def draft_reference(case: Case, *, mark: bool = True) -> str:
    """A starting point for reference.txt: the machine transcript in the
    reference format, with the detector's findings already marked. A person
    then corrects the words, the speakers and the marks by ear and by eye."""

    turns = [
        turn for turn in load_transcript(case)["turns"]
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
            category = finding["cat"].split(":")[0]
            text = f"{text[:low]}{{{{{category}:{text[low:high]}}}}}{text[high:]}"
        lines.append(f"[{_precise_clock(turn.get('start') or 0)}] {speaker} {turn.get('speaker') or 1}: {text}")
    end = max((float(turn.get("end") or 0) for turn in turns), default=0.0)
    lines.append(f"[{_precise_clock(end + 0.1)}]")
    return "\n".join(lines) + "\n"


def marked_reference(interview, language) -> str:
    """An interview as reference.txt: the text as the person left it, each
    mention marked with its entity's category. Whether the entity is masked
    makes no difference, as it makes none in the reference."""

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
        category = interview.entities[mention.entity].category.split(":")[0]
        marked[mention.span] = (
            f"{text[:start]}{{{{{category}:{core}}}}}{text[start + len(core):]}"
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


def metrics(case: Case) -> dict:
    """The numbers for one case, flat: name -> value. Detection numbers are
    left out when the anonymization models are not installed."""

    from alumenans.evaluation import anonymization_scores, evaluate

    if not case.reference_path.is_file():
        raise StageUnavailable(f"{case.name}: no reference.txt yet.")
    reference, marks = parse_marked_reference(
        case.reference_path.read_text(encoding="utf-8")
    )
    report = evaluate(reference, load_transcript(case), case.pack)
    result = {
        "wer": report["recognition"]["wer"],
        "speaker_error_rate": report["speakers"]["speaker_error_rate"],
    }
    if not any(marks):
        return result

    # Detection is judged on the corrected text: in the app anonymization
    # comes after proofreading, not straight after recognition.
    turns = [
        {"speaker": turn.speaker, "start": turn.start, "text": turn.text}
        for turn in reference.turns
    ]
    try:
        # Every finding counts, whether the program suggests masking it or
        # leaving it: finding it is the program's job, deciding is not.
        found = detect(case, turns)["findings"]
    except StageUnavailable:
        return result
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
    result.update(
        {
            "detection_recall": scores["recall"],
            "detection_precision": scores["precision"],
            "category_accuracy": round(right / len(hits), 4) if hits else 0.0,
        }
    )
    return result


def load_baseline(case: Case) -> dict:
    if not case.baseline_path.is_file():
        raise StageUnavailable(
            f"{case.name}: no baseline yet. Run: python tools/corpus.py accept {case.folder.name}"
        )
    return json.loads(case.baseline_path.read_text(encoding="utf-8"))


def regressions(case: Case, current: dict, baseline: dict) -> list[str]:
    """The metrics that got worse than the baseline by more than the margin."""

    worse = []
    for name, before in sorted(baseline.items()):
        if name not in current:
            continue
        now = current[name]
        slipped = (
            now > before + case.margin
            if name in LOWER_IS_BETTER
            else now < before - case.margin
        )
        if slipped:
            worse.append(f"{name}: {before} -> {now}")
    return worse


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def _available_stages(case: Case, wanted: list[str]):
    """Yields (stage, output) for every stage that can run here."""

    transcript = load_transcript(case)
    for stage in wanted:
        try:
            yield stage, run_stage(case, stage, transcript)
        except StageUnavailable as reason:
            print(f"  {stage}: skipped. {reason}")


def command_list(arguments) -> int:
    cases = discover()
    if not cases:
        print("No cases. Create one with: python tools/corpus.py new NAME")
        return 0
    for case in cases:
        audio = case.audio
        parts = [
            "recording " + ("present" if audio and audio.is_file() else "ABSENT"),
            "transcript " + cache_status(case),
            "reference " + ("present" if case.reference_path.is_file() else "none"),
            "expected " + (", ".join(
                stage for stage in STAGES if case.snapshot_path(stage).is_file()
            ) or "none"),
        ]
        print(f"{case.name}{' (draft)' if case.draft else ''}: " + "; ".join(parts))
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
    for case in select(arguments.cases):
        print(f"{case.name}: transcribing, this takes a while...", flush=True)
        done = transcribe(case, models=arguments.models, force=arguments.force)
        print(f"{case.name}: " + ("done" if done else "cached transcript is up to date"))
    return 0


def command_draft(arguments) -> int:
    for case in select(arguments.cases):
        if case.reference_path.exists():
            print(f"{case.name}: reference.txt already exists, left as it is")
            continue
        case.reference_path.write_text(
            draft_reference(case, mark=not arguments.no_marks), encoding="utf-8"
        )
        print(f"{case.name}: wrote {case.reference_path}")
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
    changed = 0
    for case in select(arguments.cases):
        print(case.name)
        for stage, actual in _available_stages(case, arguments.stage or list(STAGES)):
            try:
                diff = compare_snapshot(case, stage, actual)
            except StageUnavailable as reason:
                print(f"  {stage}: {reason}")
                continue
            if diff is None:
                print(f"  {stage}: unchanged")
            else:
                changed += 1
                print(f"  {stage}: CHANGED (full output: {case.output_path(stage)})")
                print("\n".join("    " + line for line in diff.splitlines()))
    return 1 if changed else 0


def command_accept(arguments) -> int:
    for case in select(arguments.cases):
        print(case.name)
        for stage, actual in _available_stages(case, arguments.stage or list(STAGES)):
            updated = accept_snapshot(case, stage, actual)
            print(f"  {stage}: " + ("accepted" if updated else "unchanged"))
        if arguments.stage:
            continue
        try:
            current = metrics(case)
        except StageUnavailable as reason:
            print(f"  metrics: skipped. {reason}")
            continue
        case.baseline_path.parent.mkdir(parents=True, exist_ok=True)
        case.baseline_path.write_text(
            json.dumps(current, indent=1, sort_keys=True) + "\n", encoding="utf-8"
        )
        print("  metrics: baseline recorded")
    return 0


def command_metrics(arguments) -> int:
    for case in select(arguments.cases):
        print(case.name)
        try:
            current = metrics(case)
        except StageUnavailable as reason:
            print(f"  skipped. {reason}")
            continue
        baseline = (
            json.loads(case.baseline_path.read_text(encoding="utf-8"))
            if case.baseline_path.is_file()
            else {}
        )
        for name, value in sorted(current.items()):
            before = baseline.get(name)
            note = "" if before is None or before == value else f"  (baseline {before})"
            print(f"  {name}: {value}{note}")
    return 0


def command_flags(arguments) -> int:
    """The flag_quality stage of each case and of all together, as a table."""

    total: dict = {}
    rows = []
    for case in select(arguments.cases):
        try:
            numbers = json.loads(run_stage(case, "flag_quality"))
        except StageUnavailable as reason:
            print(f"{case.name}: skipped. {reason}")
            continue
        bands = numbers.pop("confidence")
        rows.append((case.folder.name, numbers))
        for name, value in numbers.items():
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
    for name, numbers in rows:
        print(
            f"| {name} | {numbers['words']} | {numbers['wrong_words']} "
            f"| {share(numbers['flags_on_wrong_words'], numbers['flags'])} "
            f"| {share(numbers['wrong_words_with_a_flag'], numbers['wrong_words'])} |"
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

    transcribe_ = commands.add_parser("transcribe", help="run speech recognition and cache the result")
    transcribe_.add_argument("cases", nargs="*")
    transcribe_.add_argument("--force", action="store_true", help="even if the cache is up to date")
    transcribe_.add_argument("--models", type=Path, help="folder with the speech models")
    transcribe_.set_defaults(run=command_transcribe)

    draft = commands.add_parser(
        "draft", help="write a first reference.txt from the machine transcript, to correct by hand"
    )
    draft.add_argument("cases", nargs="*")
    draft.add_argument("--no-marks", action="store_true", help="don't pre-mark personal data")
    draft.set_defaults(run=command_draft)

    reference = commands.add_parser(
        "reference", help="write reference.txt from the interview as corrected in the app"
    )
    reference.add_argument("case")
    reference.add_argument(
        "--study", type=Path, required=True, help="the study folder the app keeps the interview in"
    )
    reference.set_defaults(run=command_reference)

    for name, function, text in (
        ("run", command_run, "run the stages and show what changed since the accepted snapshots"),
        ("accept", command_accept, "record the current output as the accepted one"),
    ):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("cases", nargs="*")
        sub.add_argument("--stage", action="append", choices=list(STAGES))
        sub.set_defaults(run=function)

    metrics_ = commands.add_parser("metrics", help="quality numbers against the reference")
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
