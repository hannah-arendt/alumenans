"""Builds the frontend's dictionary about a study: its title and the list of
its interviews."""

from pathlib import Path

from alumenans.study.study import Forgotten, Study, Unstarted, Worked


def listed(study: Study) -> dict:
    """Describes a study for the study tab: its title, and one line for
    each entry of its list."""

    return {
        "folder": str(study.folder),
        "title": study.title,
        "language": study.language.code,
        "interviews": [_line(entry) for entry in study.entries],
        "problems": list(study.unreadable),
    }


def _line(entry: Worked | Unstarted | Forgotten) -> dict:
    """Describes one entry of the list. Every line has the same keys, and
    a key that does not apply to the entry has an empty value."""

    line = {
        "key": entry.key,
        "name": entry.name,
        # The interview file, if the interview has one.
        "project": "",
        # The files of the recording, if all of them exist.
        "paths": [],
        "size": 0,
        # The tab that the interview was left on. Empty before it is transcribed.
        "stage": "",
        # Whether the saved anonymized text is of the interview as it is
        # now, when the text was last saved, and the name of the saved file.
        "exported": False,
        "exported_at": None,
        "exported_file": None,
        "export_name": "",
        # When the interview was deleted. Only the record of a deleted
        # interview has it.
        "forgotten_at": None,
    }
    if isinstance(entry, Worked):
        line.update(
            project=str(entry.file),
            paths=[str(path) for path in entry.recording],
            stage=entry.stage,
            exported=entry.export.current,
            exported_at=entry.export.at,
            exported_file=entry.export.file,
            export_name=entry.export.name,
        )
    elif isinstance(entry, Unstarted):
        line.update(paths=[str(entry.file)])
    else:
        line.update(exported_at=entry.exported_at, forgotten_at=entry.forgotten_at)
    line["size"] = sum(Path(path).stat().st_size for path in line["paths"] if Path(path).is_file())
    return line
