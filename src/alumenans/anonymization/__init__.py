"""Anonymization support: everything between a transcript and its
anonymized text, apart from the user's stored annotations.

* `detectors` and `findings` search a transcript for personal data.
  `findings.detect` is the entry point. `gliner` runs one of the models.
* `groups` computes the groups of personal data from the interview and
  the findings, and holds the commands that change a group.
* `masking` writes the anonymized text.

This module itself holds the categories of personal data. It imports
nothing from the rest of the application, so any module may import it.
"""

# The categories of personal data. Every entity, every finding and every
# vocabulary entry that is personal data has one.
CATEGORIES = ("person", "org", "place", "contact", "age", "birth", "other")

# The category of a speaker's name.
PERSON = "person"

# The kinds of place. A place may say its kind after a colon: "place:city".
PLACE_KINDS = ("country", "region", "city", "district", "address")

# Every category, and a place with each of its kinds.
ALL_CATEGORIES = (*CATEGORIES, *(f"place:{kind}" for kind in PLACE_KINDS))


def base(category: str) -> str:
    """Returns the category without its kind: "place" for "place:city"."""

    return category.split(":")[0]
