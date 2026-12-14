"""Bulgarian / Russian grammar helpers used by the document templates.

Everything here is pure and deterministic so it can be unit tested.
"""
from __future__ import annotations

import datetime as _dt
from decimal import Decimal, InvalidOperation
import re

# ---------------------------------------------------------------- gender forms

# key -> (male form, female form)
CANDIDATE_FORMS = {
    "title": ("г-н", "г-жа"),
    "title_full": ("господин", "госпожа"),
    "roden": ("роден", "родена"),
    "grazhdanin": ("гражданин", "гражданка"),
    "naritsan": ("наричан", "наричана"),
    "dolupodpisan": ("долуподписаният", "долуподписаната"),
    "rabotnik": ("работник", "работничка"),
    # Russian half of the contract
    "ru_grazhdanin": ("гражданин", "гражданка"),
    "ru_rodilsya": ("родился", "родилась"),
    "ru_imenuemyi": ("именуемый", "именуемая"),
    # English contract and Invitation Letter
    "en_title": ("Mr", "Ms"),
    "en_he": ("he", "she"),
    "en_him": ("him", "her"),
    "en_his": ("his", "her"),
}

REPRESENTATIVE_FORMS = {
    "dolupodpisan": ("Долуподписаният", "Долуподписаната"),
    "v_kachestvoto": ("в качеството му", "в качеството ѝ"),
    "predstavlyavano_ot": ("представлявано от", "представлявано от"),
    "title": ("г-н", "г-жа"),
}


def gender_forms(gender: str | None, table: dict) -> dict:
    """Return {key: form} for gender 'M' or 'F'. Unknown gender -> 'роден/а' style."""
    out = {}
    for key, (male, female) in table.items():
        if gender == "F":
            out[key] = female
        elif gender == "M":
            out[key] = male
        else:
            out[key] = f"{male}/{female}"
    return out


# ---------------------------------------------------------------- numbers in words

_BG_UNITS = ["нула", "един", "два", "три", "четири", "пет", "шест", "седем", "осем", "девет",
             "десет", "единадесет", "дванадесет", "тринадесет", "четиринадесет", "петнадесет",
             "шестнадесет", "седемнадесет", "осемнадесет", "деветнадесет"]
_BG_TENS = {2: "двадесет", 3: "тридесет", 4: "четиридесет", 5: "петдесет", 6: "шестдесет"}

_RU_UNITS = ["ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять",
             "десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать", "пятнадцать",
             "шестнадцать", "семнадцать", "восемнадцать", "девятнадцать"]
_RU_TENS = {2: "двадцать", 3: "тридцать", 4: "сорок", 5: "пятьдесят", 6: "шестьдесят"}


def words_bg(n: int) -> str:
    """Bulgarian words for 0..69 (masculine, as used with 'месеца', 'дни')."""
    if n < 0 or n > 69:
        return str(n)
    if n < 20:
        return _BG_UNITS[n]
    tens, unit = divmod(n, 10)
    return _BG_TENS[tens] if unit == 0 else f"{_BG_TENS[tens]} и {_BG_UNITS[unit]}"


def words_ru(n: int) -> str:
    """Russian words for 0..69 (masculine)."""
    if n < 0 or n > 69:
        return str(n)
    if n < 20:
        return _RU_UNITS[n]
    tens, unit = divmod(n, 10)
    return _RU_TENS[tens] if unit == 0 else f"{_RU_TENS[tens]} {_RU_UNITS[unit]}"


_EN_UNITS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
             "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen",
             "nineteen"]
_EN_TENS = {2: "twenty", 3: "thirty", 4: "forty", 5: "fifty", 6: "sixty"}


def words_en(n: int) -> str:
    """English words for 0..69."""
    if n < 0 or n > 69:
        return str(n)
    if n < 20:
        return _EN_UNITS[n]
    tens, unit = divmod(n, 10)
    return _EN_TENS[tens] if unit == 0 else f"{_EN_TENS[tens]}-{_EN_UNITS[unit]}"


def months_en(n: int) -> str:
    return "month" if n == 1 else "months"


def days_en(n: int) -> str:
    return "day" if n == 1 else "days"


def _count_bg(n, one: str, many: str) -> str:
    """Bulgarian count agreement: the singular only for exactly 1 („1 месец“, „21 месеца“, „1,5 месеца“). Takes an
    int, a numeric string or anything else (None, „—“ -> the plural, as „— дни“)."""
    try:
        num = Decimal(str(n).replace(",", ".").strip())
    except (InvalidOperation, ValueError):
        return many
    return one if num == 1 else many


def months_bg(n) -> str:
    return _count_bg(n, "месец", "месеца")


def days_bg(n) -> str:
    return _count_bg(n, "ден", "дни")


def years_bg(n) -> str:
    return _count_bg(n, "година", "години")


def months_ru(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "месяц"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return "месяца"
    return "месяцев"


def days_ru(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "день"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return "дня"
    return "дней"


def term_text_bg(months: int | None) -> str:
    """'36 месеца' -> used in 'Продължителност на договора'. 36 -> '3 години'."""
    if not months:
        return ""
    if months % 12 == 0:
        years = months // 12
        return f"{years} {years_bg(years)}"
    return f"{months} {months_bg(months)}"


# ---------------------------------------------------------------- formatting

def fmt_date(value) -> str:
    """ISO date (yyyy-mm-dd) or date -> dd.mm.yyyy. Empty -> ''."""
    if not value:
        return ""
    if isinstance(value, (_dt.date, _dt.datetime)):
        return value.strftime("%d.%m.%Y")
    s = str(value).strip()
    try:
        return _dt.date.fromisoformat(s[:10]).strftime("%d.%m.%Y")
    except ValueError:
        return s  # already free text, keep what the operator typed


def parse_date(value) -> str | None:
    """Accept dd.mm.yyyy, dd/mm/yyyy, dd-mm-yyyy, yyyy-mm-dd; return ISO or None. Raises ValueError on garbage.

    The whole text must be the date: trailing characters are refused, never cut off. The year has four digits:
    a two-digit year has no safe century (a birth year „60“ is 1960, a passport expiry „30“ is 2030), so it is
    refused with a message instead of being guessed."""
    if value is None:
        return None
    s = str(value).strip().rstrip(".").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            d = _dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
        if d.year < 1900:   # in the right form, but a typo such as „0202“: say what is wrong
            raise ValueError(f"Невалидна дата: {value!r} – годината не може да е преди 1900")
        return d.isoformat()
    if re.fullmatch(r"\d{1,2}[./-]\d{1,2}[./-]\d{2}", s):
        raise ValueError(f"Невалидна дата: {value!r} – годината трябва да е с 4 цифри (дд.мм.гггг)")
    raise ValueError(f"Невалидна дата: {value!r} (очаква се дд.мм.гггг)")


def fmt_money(value) -> str:
    """620.2 -> '620.20'."""
    if value in (None, ""):
        return ""
    try:
        return f"{float(str(value).replace(',', '.')):.2f}"
    except ValueError:
        return str(value)


# ---------------------------------------------------------------- Bulgarian -> Latin (English documents)
# Official streamlined system (Bulgarian Transliteration Act, 2009): one Latin form per letter,
# "ия" at the end of a word -> "ia", and "България" -> "Bulgaria". Deterministic, so the English half
# of a document never prints Cyrillic for names, companies and addresses that have no stored English form.
_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ж": "zh", "з": "z", "и": "i", "й": "y",
    "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sht", "ъ": "a", "ь": "y", "ю": "yu", "я": "ya",
    # Russian and Ukrainian letters the Bulgarian table has not: without them a name such as „Пётр“ or „Олексій“
    # kept Cyrillic letters inside the English text
    "ё": "yo", "ы": "y", "э": "e", "і": "i", "ї": "yi", "є": "ye", "ґ": "g",
}
_CYRILLIC_RUN = r"[А-Яа-яЁёІіЇїЄєҐґ]"


def _translit_word(word: str) -> str:
    if word.lower() == "българия":
        return "BULGARIA" if word.isupper() else "Bulgaria"
    lower = word.lower()
    tail = ""
    if lower.endswith("ия") and len(lower) > 2:
        tail = "IA" if word.isupper() else "ia"
        word, lower = word[:-2], lower[:-2]
    out = []
    upper_word = word.isupper() and len([c for c in word if c.isalpha()]) > 1
    for ch, lo in zip(word, lower):
        lat = _TRANSLIT.get(lo)
        if lat is None:
            out.append(ch)
        elif upper_word:
            out.append(lat.upper())
        elif ch != lo:                      # capital letter: Ж -> Zh, Щ -> Sht
            out.append(lat[0].upper() + lat[1:])
        else:
            out.append(lat)
    return "".join(out) + tail


def translit_bg(text) -> str:
    """Latin form of Bulgarian text (names, company names, addresses); other characters are kept."""
    if not text:
        return ""
    return "".join(_translit_word(t) if re.match(_CYRILLIC_RUN, t) else t
                   for t in re.split(f"({_CYRILLIC_RUN}+)", str(text)))


# closed vocabularies: an unknown value stays empty (the document shows a blank line), never guessed
CURRENCY_EN = {"евро": "euro", "eur": "euro", "euro": "euro", "лв": "BGN", "лв.": "BGN", "лева": "BGN", "bgn": "BGN"}
ROLE_EN = {"управител": "Manager", "управителка": "Manager", "изпълнителен директор": "Executive Director",
           "собственик": "Owner", "собственик и управител": "Owner and Manager",
           "собственик управител": "Owner and Manager", "прокурист": "Procurator", "директор": "Director"}


def lookup_en(table: dict, value) -> str:
    return table.get(" ".join(str(value or "").lower().split()), "")
