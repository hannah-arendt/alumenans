"""The object pywebview puts into the page as `window.pywebview.api`: one
method for each operation (`alumenans.session.OPERATIONS`), and nothing
else. pywebview gives the page every public method it finds and walks into
every public attribute, so what is not for the page is private here."""

from alumenans import operations  # noqa: F401  (declares the operations)
from alumenans.operations.view import view
from alumenans.session import OPERATIONS, Session
from alumenans.shell import Shell


class AppApi:
    def __init__(self, transcriber, ready_callback=None):
        self._shell = Shell(transcriber, ready_callback)
        self._session = Session(self._shell, view)


def _method(name):
    def method(self, *arguments):
        return self._session.call(name, *arguments)

    method.__name__ = name
    method.__doc__ = OPERATIONS[name].run.__doc__
    return method


for _name in OPERATIONS:
    setattr(AppApi, _name, _method(_name))
