"""Findings that need no model: patronymics, given names, ages, dates of birth."""

import re

# ---------------------------------------------------------------------------
# Case-insensitive layers.
#
# Natasha and the rules rely on the capital letter and go completely blind
# on lower-case text. A transcript from a voice recorder does not respect
# case, so everything below is matched case-insensitively and works even on
# text that is entirely lower-case.
# ---------------------------------------------------------------------------

# Patronymics: the suffix almost never occurs in other words, so the signal
# stays reliable even without a capital letter.
PATRONYMIC = re.compile(
    r"(?<![0-9A-Za-zА-Яа-яЁё_])[а-яёa-z]{3,}(?:ович|евич|ьевич|овна|евна|ьевна|инична)"
    r"(?:[ауые]|ем|ой|ны|ем)?(?![0-9A-Za-zА-Яа-яЁё_])",
    re.IGNORECASE,
)


# Given names, including diminutives: what is heard most often in interviews.
GIVEN_NAMES = """
александр саша сашка сашенька шура шурик алексей алёша алеша лёша леша лёха
анатолий толя толик андрей андрюша андрюха антон антоша аркадий арсений сеня
артём артем тёма тема артур борис боря вадим валентин валера валерий василий вася
виктор витя витёк владимир вова володя вовка владислав влад вячеслав слава
геннадий гена георгий гоша жора григорий гриша данил даниил данила денис дима
дмитрий димон евгений женя егор ефим захар иван ваня ванька игорь илья илюша
кирилл коля константин костя лев лёва лева леонид лёня леня макар максим макс
марк матвей михаил миша мишка никита коля николай олег павел паша пётр петр петя
роман рома ростислав руслан рустам савелий семён семен сёма сема сергей серёжа
сережа серёга серега станислав стас степан стёпа степа тарас тимофей тимур
фёдор федор федя филипп эдуард эдик юрий юра яков яша ярослав
александра алла алина алёна алена анастасия настя настенька анна аня анюта
антонина тоня валентина валя валерия лера варвара варя вера вероника виктория вика
галина галя дарья даша диана евгения женя екатерина катя катюша елена лена леночка
елизавета лиза зинаида зина зоя инна ирина ира ирочка карина кристина ксения ксюша
лариса лидия лида лилия любовь люба людмила люда мила маргарита рита марина марья
мария маша машенька надежда надя наталья наташа нина оксана олеся ольга оля
полина раиса регина римма светлана света софья соня таисия тамара татьяна таня
танюшка ульяна фаина эльвира юлия юля яна ярослава
""".split()


NAME_RE = re.compile(
    r"(?<![0-9A-Za-zА-Яа-яЁё_])(?:"
    + "|".join(sorted((re.escape(n) for n in GIVEN_NAMES), key=len, reverse=True))
    + r")(?:[аеиоуыюя]|ой|ей|ем|ом|ку|ке|ки|шу|ше|ши)?(?![0-9A-Za-zА-Яа-яЁё_])",
    re.IGNORECASE,
)


# Age. Separate from dates: in live speech it sounds like «ей 22» ("she's
# 22"), «мне под сорок» ("I'm nearly forty"), «лет в двадцать» ("at about
# twenty") — without the word «год» ("year") half the time.
AGE_RES = [
    re.compile(r"(?<![0-9A-Za-zА-Яа-яЁё_])(?:мне|тебе|ему|ей|нам|им|вам)\s+"
               r"(?:было\s+|уже\s+|тогда\s+|сейчас\s+|около\s+|почти\s+|под\s+)*"
               r"\d{1,3}(?:\s*(?:год[ауе]?|года|лет))?(?![0-9A-Za-zА-Яа-яЁё_])",
               re.IGNORECASE),
    re.compile(r"(?<![0-9A-Za-zА-Яа-яЁё_])\d{1,3}\s*(?:год[ауе]?|года|лет)"
               r"(?![0-9A-Za-zА-Яа-яЁё_])", re.IGNORECASE),
    re.compile(r"(?<![0-9A-Za-zА-Яа-яЁё_])(?:в\s+возрасте|возраст)\s+\d{1,3}"
               r"(?![0-9A-Za-zА-Яа-яЁё_])", re.IGNORECASE),
    re.compile(r"(?<![0-9A-Za-zА-Яа-яЁё_])\d{1,3}[-\s]?летн[а-яё]{1,4}"
               r"(?![0-9A-Za-zА-Яа-яЁё_])", re.IGNORECASE),
    re.compile(r"(?<![0-9A-Za-zА-Яа-яЁё_])(?:лет|года)\s+(?:в|до|после|около)\s+"
               r"(?:двадцат|тридцат|сорок|пятидесят|шестидесят)[а-яё]*"
               r"(?![0-9A-Za-zА-Яа-яЁё_])", re.IGNORECASE),
]


# Date of birth. Ordinary mentions of years are left alone — in an
# interview they are content, not an identifying feature.
BIRTH_RES = [
    re.compile(r"(?<![0-9A-Za-zА-Яа-яЁё_])(?:родил[ася]{2,3}|рождени[яе]|день\s+рождения|"
               r"дата\s+рождения|р\.)\s*(?:в\s+)?[^.,;\n]{0,28}?"
               r"\d{1,2}[.\/]\d{1,2}[.\/]\d{2,4}", re.IGNORECASE),
    re.compile(r"(?<![0-9A-Za-zА-Яа-яЁё_])(?:родил[ася]{2,3}|рождени[яе])\s*"
               r"(?:в\s+)?\d{1,2}\s+(?:январ|феврал|март|апрел|ма|июн|июл|август|"
               r"сентябр|октябр|ноябр|декабр)[а-яё]{0,3}(?:\s+\d{4})?", re.IGNORECASE),
    re.compile(r"(?<![0-9A-Za-zА-Яа-яЁё_])\d{1,2}[.\/]\d{1,2}[.\/](?:19|20)\d{2}"
               r"(?![0-9A-Za-zА-Яа-яЁё_])"),
]


CASELESS = [
    (PATRONYMIC, "person", "strong"),
    (NAME_RE, "person", "strong"),
] + [(r, "age", "strong") for r in AGE_RES] + [(r, "birth", "strong") for r in BIRTH_RES]


def caseless_spans(text):
    """Findings that don't care about case."""
    out = []
    for pattern, cat, conf in CASELESS:
        for m in pattern.finditer(text):
            start, stop = m.start(), m.end()
            while stop > start and text[stop-1] in ".,-+&":
                stop -= 1
            out.append({"start": start, "stop": stop, "cat": cat,
                        "conf": conf, "by": "словарь"})
    return out


WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё'-]*")


# ---------------------------------------------------------------------------
# Rules that rely on the capital letter, and contacts.
#
# Where a rule is about the word after a lead word ("street", "company"), the
# pattern matches both and the finding is its group `name`: the lead word
# stays in the text.
# ---------------------------------------------------------------------------

_LB = r"(?<![0-9A-Za-zА-Яа-яЁё_])"
_RB = r"(?![0-9A-Za-zА-Яа-яЁё_])"
_CAP = r"[А-ЯЁ][а-яё-]+"
_SURNAME = r"(?:ов|ев|ёв|ин|ын|енко|швили|дзе|ян|ук|юк)(?:[ауыме]|ым|ом|ой|ых|их)?"
_PATRONYMIC = r"(?:ович|евич|ьевич|овна|евна|ьевна|инична)(?:[ауые]|ем|ой|ны)?"
_HOUSE = r"(?:\s*,?\s*д(?:ом)?\.?\s*\d+[а-я]?)?(?:\s*,?\s*кв\.?\s*\d+)?"
_GEO_LEAD = (
    r"(?:город|улиц|проспект|переулк|переул|набережн|бульвар|шоссе|площад|"
    r"деревн|сел|посёлк|поселк|микрорайон|район|област|кра[йея]|станиц|хутор)[а-яё]*"
)
_LEGAL_FORMS = r"ООО|ЗАО|ОАО|ПАО|АО|ИП|НКО|АНО|ФГБОУ|ФГБУ|МБОУ|ГБОУ|ГБУ|МУП|ГУП"
# Words after which quotation marks do mean an organization. Without one,
# «...» is direct speech, irony or a term.
_ORG_LEAD = (
    r"(?:" + _LEGAL_FORMS + r"|"
    r"компани|фирм|заво[дт]|фабрик|банк|магазин|кафе|ресторан|издательств|газет|журнал|"
    r"телеканал|радиостанци|центр|фонд|агентств|бюро|институт|университет|академи|колледж|"
    r"техникум|школ|гимнази|лице[йя]|садик|больниц|поликлиник|клиник|санатори|комбинат|"
    r"холдинг|корпораци|концерн|студи|салон|ателье|аптек|гостиниц|отел|театр|музе|"
    r"библиотек|ансамбл|организаци|предприяти|учреждени|ассоциаци|профсоюз|"
    r"проект|платформ|сервис)[а-яё]*"
)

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

# Common nouns that end like surnames.
_NOT_SURNAMES = frozenset(
    "один магазин причин мужчин женщин машин картин величин господин середин половин "
    "витрин корзин гостин долин равнин морщин единственн россиян христиан апельсин "
    "карантин бензин магнитин".split()
)
_SENTENCE_START = re.compile(r"(?:[.!?…]|\n)\s*[«\"(—–-]*\s*$")
_INFLECTED_SURNAME = re.compile(r"(?:ов|ев|ёв|ин|ын)(?:а|у|ы|е|ой|ым|ом|ых|их)$", re.IGNORECASE)


def _doubtful_surname(match: re.Match) -> bool:
    """A lone word with a surname's ending that may well be an ordinary one.
    At the start of a sentence the capital letter proves nothing, unless
    the word is in a form that common nouns of this shape do not take."""

    word = match.group(0)
    if word.lower() in _NOT_SURNAMES:
        return True
    before = "\n" + match.string[max(0, match.start() - 80) : match.start()]
    return bool(_SENTENCE_START.search(before)) and not _INFLECTED_SURNAME.search(word)


# (category, pattern, doubtful): `doubtful` is True, False, or a function of
# the match. In order: on a tie the earlier rule wins.
CAPITAL_RULES = [
    # The name after "street", "town" and the like, with a house number.
    ("place", re.compile(_GEO_LEAD + r"\s{1,2}(?P<name>" + _CAP + _HOUSE + r")"), False),
    (
        "place",
        re.compile(
            _LB + r"(?:ул|пр-т|просп|пер|наб|бул|ш|г|гор|д|пос|с)\.\s{0,2}"
            r"(?P<name>" + _CAP + _HOUSE + r")"
        ),
        False,
    ),
    # Given name, patronymic, surname; given name and patronymic.
    ("person", re.compile(_LB + _CAP + r"\s" + _CAP + r"\s[А-ЯЁ][а-яё]+" + _SURNAME + _RB), False),
    ("person", re.compile(_LB + _CAP + r"\s[А-ЯЁ][а-яё]+" + _PATRONYMIC + _RB), False),
    # Initials on either side of a capitalized word.
    ("person", re.compile(_LB + _CAP + r"\s?[А-ЯЁ]\.\s?[А-ЯЁ]\."), False),
    ("person", re.compile(_LB + r"[А-ЯЁ]\.\s?[А-ЯЁ]\.\s?" + _CAP), False),
    # A surname next to another capitalized word, in either order.
    ("person", re.compile(_LB + _CAP + r"\s[А-ЯЁ][а-яё]{2,}" + _SURNAME + _RB), False),
    ("person", re.compile(_LB + r"[А-ЯЁ][а-яё]{2,}" + _SURNAME + r"\s" + _CAP + _RB), False),
    # A lone surname.
    ("person", re.compile(_LB + r"[А-ЯЁ][а-яё]{2,}" + _SURNAME + _RB), _doubtful_surname),
    # These endings are adjectives first of all.
    (
        "person",
        re.compile(_LB + r"[А-ЯЁ][а-яё]{2,}(?:ский|ская|цкий|цкая|ского|скому|ской)" + _RB),
        True,
    ),
    ("org", re.compile(_LB + r"(?:" + _LEGAL_FORMS + r")\s*«[^»\n]{2,60}»"), False),
    (
        "org",
        re.compile(_ORG_LEAD + r"\s{1,2}(?P<name>«[^»\n]{2,60}»)", re.IGNORECASE),
        False,
    ),
    ("org", re.compile(_ORG_LEAD + r"\s{1,2}(?P<name>[А-ЯЁ][А-Яа-яЁё-]{2,})"), False),
]


def _rule_spans(rules, by):
    def spans(text):
        out = []
        for category, pattern, doubtful in rules:
            for match in pattern.finditer(text):
                group = "name" if "name" in pattern.groupindex else 0
                weak = doubtful(match) if callable(doubtful) else doubtful
                out.append(
                    {
                        "start": match.start(group),
                        "stop": match.end(group),
                        "cat": category,
                        "conf": "weak" if weak else "strong",
                        "by": by,
                    }
                )
        return out

    return spans


contact_spans = _rule_spans([("contact", pattern, False) for pattern in CONTACT_RES], "contact")
capital_spans = _rule_spans(CAPITAL_RULES, "rule")
