"""Operations about the program itself: its interface language, the
researcher's name, the window."""

from alumenans import i18n
from alumenans.paths import state_file
from alumenans.session import Refused, State, operation

RESEARCHER_FILE = state_file(".researcher")


def researcher_name() -> str:
    path = RESEARCHER_FILE
    try:
        return path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    except OSError:
        return ""


@operation()
def settings(state: State, researcher: str | None = None):
    """The researcher's name: exported interviews are signed with it."""

    path = RESEARCHER_FILE
    try:
        if researcher is not None:
            path.write_text(researcher.strip()[:80], encoding="utf-8")
        current = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    except OSError as error:
        raise Refused(str(error)[:200]) from None
    return {"researcher": current}


@operation()
def get_ui_language(state: State):
    """The interface language, and the choices, for the language switch."""

    return {"language": i18n.get_language(), "languages": list(i18n.LANGUAGES)}


@operation()
def set_ui_language(state: State, code: str):
    """Switches the interface language and remembers it.

    Only the interface: the recording language, the models and the
    pseudonyms written into transcripts do not depend on it."""

    return {"language": i18n.set_language(code)}


@operation()
def mark_interface_ready(state: State, *, shell):
    shell.show()
    return {}
