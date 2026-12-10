"""Operations on a recording: choosing one, and its transcription."""

from pathlib import Path

from alumenans.i18n import t
from alumenans.interview_name import group_parts, parse_interview_name
from alumenans.session import (
    WITH_STUDY,
    Chosen,
    Moved,
    Open,
    Recording,
    Refused,
    State,
    Unlocked,
    operation,
    transition,
)
from alumenans.storage.interview_store import interview_path_for
from alumenans.transcription.core import validate_media_path, validate_speaker_count

MEDIA_SUFFIXES = {".mp3", ".wav", ".wma", ".mp4", ".m4a", ".ogg"}


@transition(*WITH_STUDY)
def choose_media(state: Unlocked | Chosen | Open, path: str = "", parts: list[str] | None = None, *, shell):
    """Chooses a recording. With a path, directly; without one, via a dialog.

    The path comes from the series list: hunting for the file in a dialog
    when it is already shown on screen is needless work."""

    if shell.transcribing():
        raise Refused(t("api.stop_current_transcription_first"))
    if path:
        chosen = validate_media_path(path)
        files = [validate_media_path(item) for item in (parts or [])] or _siblings(chosen)
    else:
        selected = shell.ask(
            "open",
            directory=str(state.study.folder),
            allow_multiple=False,
            file_types=(t("api.filetype_media"), t("api.filetype_all")),
        )
        if selected is None:
            return {"cancelled": True}
        chosen = validate_media_path(selected)
        files = _siblings(chosen)
    shell.transcriber.reset()
    # The parts of an interrupted interview are all taken at once: it is
    # one conversation, and transcribing it in halves means getting two
    # different "Speaker 1"s and turn numbering starting over.
    paths = [Path(item) for item in files]
    if chosen not in paths:
        paths.insert(0, chosen)
    recording = Recording.of(paths)
    file_parts = recording.parts()
    parsed = parse_interview_name(paths[0])
    return Moved(
        Chosen(state.study, recording),
        {
            "cancelled": False,
            "name": paths[0].name,
            "label": parsed.label,
            "interviewer": parsed.interviewer,
            "respondent": parsed.respondent,
            "path": str(paths[0]),
            "size": sum(item.stat().st_size for item in paths),
            "extension": paths[0].suffix.lower()[1:].upper(),
            "duration": sum(item["duration"] for item in file_parts),
            "audio_token": recording.token,
            "parts": file_parts,
            "project": str(interview_path_for(paths[0], state.study.folder)),
        },
    )


def _siblings(path):
    """Other parts of the same interview lying alongside.

    The person picks a file, not a recording: they click the first part
    meaning the whole conversation. The program finds the second part
    itself, which is exactly why the file name contains a number."""

    neighbours = [item for item in sorted(Path(path).parent.glob("*")) if item.suffix.lower() in MEDIA_SUFFIXES]
    key = parse_interview_name(path).key
    for group in group_parts(neighbours):
        if parse_interview_name(group[0]).key == key:
            return group
    return [Path(path)]


@operation(Chosen, Open)
def start_transcription(state: Chosen | Open, speaker_count: int = 2, *, shell):
    if state.recording is None:
        raise Refused(t("api.choose_media_first"))
    speakers = validate_speaker_count(speaker_count)
    return shell.transcriber.start(list(state.recording.paths), state.study.language.code, speakers)


@operation()
def get_transcription_status(state: State, *, shell):
    return shell.transcriber.status()


@operation()
def cancel_transcription(state: State, *, shell):
    return shell.transcriber.cancel()


@transition()
def reset_transcription(state: State, *, shell):
    """Starts over: no recording is chosen and no interview is open."""

    result = shell.transcriber.reset()
    if result.get("ok") and isinstance(state, (Chosen, Open)):
        return Moved(Unlocked(state.study), result)
    return result
