"""Findings that need no model: contacts and identification numbers, by
their form."""

import re

WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё'-]*")

_LB = r"(?<![0-9A-Za-zА-Яа-яЁё_])"
_RB = r"(?![0-9A-Za-zА-Яа-яЁё_])"

CONTACT_RES = [
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    re.compile(r"https?://\S+|" + _LB + r"(?:www|вк|vk)\.[a-zа-я0-9./_-]+", re.IGNORECASE),
    re.compile(r"(?:\+7|" + _LB + r"8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}" + _RB),
    re.compile(r"@[A-Za-z][A-Za-z0-9_]{3,}"),
    # SNILS, the Russian social insurance number.
    re.compile(_LB + r"\d{3}-\d{3}-\d{3}[\s-]?\d{2}" + _RB),
    re.compile(_LB + r"ИНН[\s№:]*\d{10,12}" + _RB, re.IGNORECASE),
    re.compile(_LB + r"паспорт[а-яё]*[\s№:]*\d{2}\s?\d{2}\s?\d{6}" + _RB, re.IGNORECASE),
]


def contact_spans(text):
    return [
        {"start": match.start(), "stop": match.end(), "cat": "contact", "by": "contact"}
        for pattern in CONTACT_RES
        for match in pattern.finditer(text)
    ]
