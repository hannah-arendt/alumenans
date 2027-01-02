"""The transcript as a data structure: turns of timed words, and the edits on them.

Pure and self-contained: no models, no storage, no window, and no imports
from the rest of the app. `transcript` holds the types and the ways to read
them, `editing` the ways to change them. `speech_table` holds the table of
the speech model that a transcript was read from."""
