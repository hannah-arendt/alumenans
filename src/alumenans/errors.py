"""Errors whose message is written for the user."""

from __future__ import annotations


class UserError(Exception):
    """An error whose message is shown to the user.

    Raise it, or a subclass of it, when something that the user asked for
    cannot be done, and write the message in the language of the interface
    (`alumenans.i18n.t`). An error of any other type is a bug in the app:
    the user is told only that something went wrong.

    `kind` says what the user interface should do about the error. The
    default, "refused", is to show the message."""

    kind = "refused"
