"""Operations about the program itself: its interface language and the
window."""

from alumenans import i18n
from alumenans.session import State, operation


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
