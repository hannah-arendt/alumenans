"""Operations about the program itself: its interface language, the
researcher's name, the window."""

from alumenans import i18n
from alumenans.paths import state_file
from alumenans.session import operation

RESEARCHER_FILE = state_file(".researcher")


def researcher_name() -> str:
    path = RESEARCHER_FILE
    try:
        return path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    except OSError:
        return ""


@operation()
def settings(state, researcher=None):
    """The researcher's name: exported interviews are signed with it."""

    path = RESEARCHER_FILE
    try:
        if researcher is not None:
            path.write_text(str(researcher).strip()[:80], encoding="utf-8")
        current = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    except OSError as error:
        return {"ok": False, "error": str(error)[:200]}
    return {"researcher": current}


@operation()
def get_ui_language(state):
    """The interface language, and the choices, for the language switch."""

    return {"language": i18n.get_language(), "languages": list(i18n.LANGUAGES)}


@operation()
def set_ui_language(state, code):
    """Switches the interface language and remembers it.

    Only the interface: the recording language, the models and the
    pseudonyms written into transcripts do not depend on it."""

    return {"language": i18n.set_language(code)}


@operation()
def mark_interface_ready(state, *, shell):
    shell.show()
    return {}
