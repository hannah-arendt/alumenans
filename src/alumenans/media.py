"""Media files: the formats that a recording may be in, and how long a file is."""

from __future__ import annotations

import math
import wave
from pathlib import Path

from alumenans.errors import UserError
from alumenans.i18n import t

SUFFIXES = frozenset({".mp3", ".wav", ".wma", ".mp4", ".m4a", ".ogg"})


class MediaError(UserError):
    """A file cannot be used as a recording. The message is written for the user."""


def validate(path: str | Path) -> Path:
    """Checks that `path` is an existing file in one of the supported
    formats. Returns the resolved path. Raises MediaError otherwise."""

    media = Path(path).expanduser()
    if not media.is_file():
        raise MediaError(t("transcription.file_not_found"))
    if media.suffix.lower() not in SUFFIXES:
        allowed = ", ".join(sorted(suffix[1:].upper() for suffix in SUFFIXES))
        raise MediaError(t("transcription.unsupported_file", allowed=allowed))
    return media.resolve()


def duration(path: str | Path) -> float | None:
    """Returns the duration of a media file in seconds, without decoding
    the whole file. Returns None if the duration cannot be read."""

    try:
        import mutagen

        length = float(mutagen.File(Path(path)).info.length)
        if math.isfinite(length) and length > 0:
            return length
    except Exception:
        pass

    # mutagen does not read every WAV file, but the player needs the
    # duration of each file of a recording to know which file to seek in.
    if Path(path).suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as source:
                rate = source.getframerate()
                if rate:
                    length = source.getnframes() / rate
                    return length if length > 0 else None
        except Exception:
            return None
    return None
