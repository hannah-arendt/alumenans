"""The names of the files the program writes for the person.

They are in English whatever the language of the recording and of the
interface: a file goes to colleagues and into archives, and its name
should not depend on who made it.
"""

from __future__ import annotations

from alumenans.storage.interview_store import interview_stem


def anonymized_text(recording: str) -> str:
    """The anonymized transcript of the interview in this recording. The
    parts of an interrupted interview give one name."""

    return f"{interview_stem(recording)}-transcript-anonymized.txt"


def key(recording: str) -> str:
    """The key that undoes the anonymization: the text inside the archive."""

    return f"KEY-{interview_stem(recording)}-keep-separately.txt"
