"""Form field definitions shared by the HTML forms and the save handlers."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .db import VISA_TYPES
from .grammar import days_bg, months_bg, parse_date, years_bg


@dataclass(frozen=True)
class F:
    name: str
    label: str
    kind: str = "text"       # text | textarea | date | int | select | gender | bool | country | email
    required: bool = False
    help: str = ""
    options: tuple = ()
    wide: bool = False


GENDER = (("", "—"), ("M", "мъж"), ("F", "жена"))

CANDIDATE = [
    # задание, раздел 02: задължителни при създаване
    F("name_lat", "Име на латиница (по паспорт)", required=True),
    F("name_cyr", "Име на кирилица", required=True, help="Както ще се изписва в документите"),
    F("birth_date", "Дата на раждане", "date", required=True),
    F("passport_no", "Номер на паспорт", required=True),
    F("citizenship_id", "Страна на произход", "country", required=True),
    F("birth_place", "Място на раждане", required=True, help="Както е в паспорта, напр. Tashkent Region"),
    F("passport_issue_date", "Дата на издаване на паспорта", "date", required=True),
    F("passport_expiry", "Валидност на паспорта", "date", required=True),
    # незадължителни
    F("visa_type", "Тип виза", "select", options=(("", "—"),) + tuple((v, v) for v in VISA_TYPES),
      help="Определя кои бланки се генерират, през кои етапи минава работникът и какъв е срокът на договора. Нужен е при "
           "генериране"),
    F("residence_address", "Адрес на местоживеене", wide=True,
      help="Влиза в декларацията за жилище"),
    F("lnch", "Номер ЛНЧ", help="Попълнете, ако работникът вече има ЛНЧ"),
    F("contact", "Контакт", help="Свободен текст за контакт (напр. посредник). Само за справка – не влиза в "
      "документите"),
    F("salary", "Заплата (ако не е по длъжността или минималната)",
      help="Основна месечна заплата за договора на този работник. Празно = заплатата от длъжността, а ако няма – "
           "минималната работна заплата (страница „Консултант“). Заплата, въведена в случая, е с предимство"),
    F("gender", "Пол", "gender", help="Нужен за роден/родена, г-н/г-жа в документите"),
    F("birth_country_id", "Държава на раждане", "country"),
    F("passport_issued_by", "Паспорт – издаден от", help="Празно = страната на произход"),
    F("phone", "Телефон", help="Телефон на работника. Не влиза в документите (в Заявлението е телефонът от "
      "„Консултант“)"),
    F("email", "Имейл", "email", help="Имейл адрес на работника за покани и комуникация"),
    F("address_bg", "Адрес в България (за Заявлението)", wide=True),
    F("marital_status", "Семейно положение"),
    F("education", "Образование"),
    F("specialty", "Специалност"),
    F("qualification", "Квалификация"),
    F("notes", "Бележки", "textarea", wide=True, help="Само за вашата справка, не влиза в документите"),
]

EMPLOYER = [
    # задание, раздел 01: шестте задължителни полета
    F("name", "Име (с правната форма, напр. ЕООД)", required=True, wide=True),
    F("eik", "ЕИК", required=True, help="Само цифри; интервалите се махат автоматично"),
    F("address", "Седалище", required=True, wide=True),
    F("rep_name", "МОЛ – три имена", required=True, help="Материалноотговорното лице. Подписва документите"),
    F("phone", "Телефон за контакт", required=True),
    F("email", "Имейл за контакт", "email", required=True),
    # незадължителни
    F("rep_egn", "ЕГН на МОЛ", help="Обосновка и декларации. За чужденец – неговият ЛНЧ"),
    F("rep_role", "Длъжност на МОЛ", help="напр. управител"),
    F("rep_gender", "Пол на МОЛ", "gender"),
    # English half of the documents (BG/EN contract, Invitation Letter)
    F("name_en", "Име на английски (латиница)", wide=True,
      help="За английската част. Празно = автоматично на латиница от българското име (напр. ZHELYAZKOV TREYD OOD)"),
    F("address_en", "Седалище на английски (латиница)", wide=True,
      help="Празно = автоматично на латиница (гр. София → gr. Sofia)"),
    F("rep_name_en", "МОЛ на латиница", help="Празно = автоматично на латиница"),
    F("rep_role_en", "Длъжност на МОЛ на английски", help="напр. Manager. Празно = по длъжността (управител → Manager)"),
    F("notes", "Бележки", "textarea", wide=True, help="Само за вашата справка, не влиза в документите"),
]

POSITION = [
    F("title", "Длъжност", required=True),
    F("nkpd", "Код по НКПД", help="8 цифри (напр. 96220001). Влиза в Заявление, трудов договор, обосновка и ДХ"),
    F("salary", "Основна заплата (по подразбиране)",
      help="Месечна заплата за трудовия договор на тази длъжност, само число (напр. 700 или 620.20). "
           "Празно = минималната работна заплата от „Консултант“. Заплата при работника или в случая е с предимство"),
    F("title_en", "Длъжност на английски", help="За английската част на договора и Invitation Letter, "
      "напр. Kitchen worker. Превод, пише се веднъж. Празно = празен ред в документа"),
    F("title_ru", "Длъжност на руски", help="За руската част на договора. Празно = българската"),
    F("occupation_class", "Клас професии", help="напр. неквалифицирани работници"),
    F("workplace", "Място на работа (адрес на обекта)", wide=True),
    F("reporting_line", "Пряко подчинение", wide=True),
    F("obosnovka", "Обосновка – текст", "textarea", wide=True,
      help="Първоначално наемане (3 години). Всеки ред е отделен абзац. Пише се веднъж за длъжността."),
    F("obosnovka_ext", "Обосновка при удължаване – текст", "textarea", wide=True,
      help="Ползва се при тип виза „Удължаване“. Празно = текстът отгоре. Всеки ред е отделен абзац."),
    F("dh_purpose", "ДХ: I. Основна цел на длъжността", "textarea", wide=True),
    F("dh_duties", "ДХ: II. Основни трудови задължения", "textarea", wide=True, help="По едно на ред"),
    F("dh_responsibilities", "ДХ: III. Отговорности", "textarea", wide=True, help="По една на ред"),
    F("dh_rights", "ДХ: IV. Права", "textarea", wide=True, help="По едно на ред"),
    F("dh_requirements", "ДХ: V. Изисквания за заемане на длъжността", "textarea", wide=True, help="По едно на ред"),
    F("dh_conditions", "ДХ: VI. Условия на труд", "textarea", wide=True, help="Всеки ред е абзац"),
]

CASE = [
    F("contract_months", "Срок на договора (месеци)", "int", help="Трудов договор и Заявление. 36 = „3 години“"),
    F("probation_months", "Изпитателен срок (месеци)", "int", help="Трудов договор. Изписва се и с думи: 6 /шест/"),
    F("salary", "Основно месечно възнаграждение", help="Трудов договор. Само число, напр. 1077 или 620.20. Празно = "
      "заплатата при работника, после от длъжността, а ако няма – минималната от „Консултант“"),
    F("currency", "Валута", help="Пише се след сумата, напр. евро"),
    F("pay_day", "Заплатата се изплаща до (число от месеца)", help="Трудов договор, напр. 30"),
    F("leave_days", "Платен годишен отпуск (дни)", "int", help="Трудов договор, обикновено 20"),
    F("extra_leave_days", "Допълнителен платен отпуск (дни)", "int", help="Трудов договор, обикновено 0"),
    F("notice_months", "Предизвестие (месеци)", "int", help="Трудов договор. Изписва се и с думи: 3 /три/"),
    F("working_time", "Работно време", wide=True,
      help="Не влиза в готовите бланки (в трудовия договор текстът е фиксиран). Попълнете само ако ваша бланка "
           "има такова поле"),
    F("contract_extension", "Продължение на договор", "bool", help="Заявление: с отметка = „Да“, без отметка = „Не“"),
    F("contract_no", "№ на трудовия договор", help="Празно = линия за попълване на ръка"),
    F("contract_date", "Дата на трудовия договор", "date", help="Празно = линия за попълване на ръка"),
    F("start_date", "Дата на постъпване", "date", help="Не влиза в готовите бланки. Попълнете само ако ваша "
      "бланка има такова поле"),
    F("directorate", "Заявление: „До директора на“", wide=True, help="напр. дирекция „Миграция“ – МВР"),
    F("notification_email", "Имейл за съобщения от Миграция", "email",
      help="Заявление, раздел „връчване на съобщенията“. Празно = имейлът за съобщения от „Консултант“"),
    F("staff_count", "Брой наети служители във фирмата (сега)", help="Заявление. Пита се за всеки случай, защото се променя"),
    F("foreign_staff_count", "От тях чужденци (брой)", help="Заявление"),
    F("doc_city", "Град, който се пише в документите", help="Декларация, договор. Напр. София"),
    F("doc_date", "Дата, която се пише в документите", "date", help="Обосновка, ДХ. Празно = линия за попълване на ръка"),
    F("reg_no", "Вх. № на заявлението (ако е различен от този в графика)",
      help="Контролен лист. Празно = „Входящ номер“ от графика на работника"),
    F("reg_date", "Дата на входиране (ако е различна от тази в графика)", "date",
      help="Контролен лист. Празно = „Дата на входиране“ от графика на работника"),
    F("status", "Бележка за състоянието на случая", help="Свободен текст само за вашата справка. Това не е "
      "статусът на работника (той е в графика)"),
    F("notes", "Бележки", "textarea", wide=True, help="Само за вашата справка, не влиза в документите"),
]

# Консултант: the agency's own details, the same in every document. (setting key, label, help)
AGENCY = [
    ("agency.rep_name", "Упълномощено лице", "Представляващото или упълномощено лице в Заявлението."),
    ("agency.phone", "Телефон", "Телефонът ви в Заявлението: полетата „contact phone“ и „Телефон и електронна поща“."),
    ("agency.email", "Имейл", "Имейлът ви в Заявлението: полето „Телефон и електронна поща“."),
    ("agency.notification_email", "Имейл за съобщения",
     "Раздел „връчване на съобщенията“ в Заявлението – ползва се, когато в случая не е въведена друга."),
    # the amount changes by law; it is typed here, never written into the program
    ("agency.min_wage", "Минимална работна заплата – сума",
     "Основната месечна заплата в договорите, когато нито в случая, нито при работника, нито при длъжността "
     "не е въведена друга (редът е: случай → работник → длъжност → минимална). Напр. 620.20"),
    ("agency.min_wage_currency", "Минимална работна заплата – валута", "Пише се след сумата, напр. евро."),
    ("agency.min_wage_from", "Минимална работна заплата – в сила от",
     "Само за справка: от коя дата е тази сума (напр. 01.01.2026). Не влиза в документите."),
]

COUNTRY = [
    F("name", "Кратко име", required=True, help="Както се вижда в списъците, напр. Узбекистан"),
    F("name_official", "Официално име (BG)", help="В документите: „гражданин на Република Узбекистан“"),
    F("name_ru_gen", "Руски – родителен падеж", help="Руската част на договора: „гражданин Республики Узбекистан“"),
    F("name_ru_instr", "Руски – творителен падеж", help="Руската част на договора: „выдан Республикой Узбекистан“"),
    F("name_en", "Официално име на английски", help="Invitation Letter и английските части на документите"),
    F("embassy", "Посолство за виза D", help="Invitation Letter: посолството, в което работникът подава за виза"),
    F("iso3", "Код в паспорта (3 букви)", help="Кодът от паспорта, напр. UZB. По него се избират бланките за "
      "държавата (колона „Държави“ в меню Бланки)"),
    F("aliases", "Други изписвания (със запетая)", help="По тях държавата се разпознава при импорт, четене от "
      "Airtable и разчитане на паспорт"),
]


# Short "where does this go" hints for fields whose label alone does not say it.
_HELP = {
    "name_lat": "Точно както в паспорта. Заявление, договор, обосновка",
    "birth_date": "дд.мм.гггг. Заявление, договор, обосновка",
    "birth_country_id": "Заявление: „държава/country“. Празно = страната на произход",
    "citizenship_id": "Почти всички документи: „гражданин на …“. По нея се избират и бланките (напр. договор на "
                      "руски или на английски)",
    "passport_no": "Почти всички документи",
    "passport_issue_date": "Не е в долните редове на паспорта – въведете ръчно",
    "passport_expiry": "Заявление, обосновка",
    "address_bg": "Заявление. Празно при първо подаване",
    "marital_status": "Заявление",
    "education": "Заявление",
    "specialty": "Заявление",
    "qualification": "Заявление",
    "name": "Точно както в Търговския регистър. Всички документи",
    "address": "Всички документи: „седалище и адрес на управление“",
    "rep_name": "Подписва договора, обосновката и декларацията",
    "rep_gender": "За „Долуподписаният/ата“ и „в качеството му/ѝ“",
    "phone": "За връзка с фирмата. Не влиза в документите (в Заявлението е телефонът от „Консултант“)",
    "email": "За връзка с фирмата. Не влиза в документите (в Заявлението е имейлът от „Консултант“)",
    "title": "Всички документи, напр. Общ работник",
    "nkpd": "8 цифри. Заявление, договор, обосновка, ДХ",
    "workplace": "Договор, обосновка, ДХ, Заявление. Ако при работника е избран адрес на месторабота, важи той",
    "reporting_line": "ДХ: „Пряко подчинение“. Празно = Управителя",
    "dh_purpose": "Един абзац",
}


def _with_help(fields):
    from dataclasses import replace
    return [f if f.help or f.name not in _HELP else replace(f, help=_HELP[f.name]) for f in fields]


CANDIDATE, EMPLOYER, POSITION = _with_help(CANDIDATE), _with_help(EMPLOYER), _with_help(POSITION)


class FormError(ValueError):
    def __init__(self, errors: dict):
        super().__init__("; ".join(errors.values()))
        self.errors = errors


def parse_form(fields: list[F], form) -> dict:
    """Validate request.form against field specs. Returns {column: value}. Raises FormError."""
    out, errors = {}, {}
    for f in fields:
        raw = form.get(f.name, "")
        raw = raw.strip() if isinstance(raw, str) else raw
        try:
            if f.kind == "date":
                out[f.name] = parse_date(raw)
            elif f.kind == "int":
                if raw == "":
                    out[f.name] = None
                else:
                    try:
                        out[f.name] = int(raw)
                    except ValueError:
                        raise ValueError("трябва да е цяло число")
            elif f.kind == "country":
                out[f.name] = int(raw) if raw else None
            elif f.kind == "bool":
                out[f.name] = 1 if raw in ("1", "on", "true", "yes") else 0
            elif f.kind == "select":
                if raw not in {v for v, _ in f.options}:
                    raise ValueError("невалиден избор")
                out[f.name] = raw
            elif f.kind == "email":
                if raw and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", raw):
                    raise ValueError("невалиден имейл")
                out[f.name] = raw
            elif f.kind == "gender":
                if raw not in ("", "M", "F"):
                    raise ValueError("невалиден пол")
                out[f.name] = raw
            else:
                out[f.name] = raw.replace("\r\n", "\n") if isinstance(raw, str) else ""
        except ValueError as exc:
            errors[f.name] = f"{f.label}: {exc}"
            continue
        if f.required and not out.get(f.name):
            errors[f.name] = f"{f.label}: задължително поле"
    if errors:
        raise FormError(errors)
    return out


# ---------------------------------------------------------------- meaning checks (after parse_form)
# parse_form checks that a value has the right shape (a date, a whole number); these check that the values make
# sense for a worker and an employment contract. They return {field: message}; the caller raises FormError, so
# nothing is saved and the message shows under the field.

ADULT_AGE = 18
MAX_PROBATION_MONTHS = 6      # Кодекс на труда, чл. 70, ал. 1: изпитателният срок е до 6 месеца
SHORT_TERM_PROBATION_MONTHS = 1   # чл. 70, ал. 1: при срок на договора, по-кратък от една година – до един месец
MIN_LEAVE_DAYS = 20           # Кодекс на труда, чл. 155, ал. 4: основният платен годишен отпуск е поне 20 дни
MAX_NOTICE_MONTHS = 12


def max_probation(contract_months) -> int:
    """The longest probation the Labour Code allows for this contract length (Кодекс на труда, чл. 70, ал. 1):
    a fixed-term contract shorter than one year – 1 month; otherwise (one year or more, or no term: 0 / None)
    6 months. One rule for the defaults of a new case (case_pipeline.case_defaults), the case form
    (check_case) and the generation of documents."""
    if contract_months and 0 < contract_months < 12:
        return SHORT_TERM_PROBATION_MONTHS
    return MAX_PROBATION_MONTHS


def _iso(value):
    import datetime as _dt
    try:
        return _dt.date.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def _years_between(born, on) -> int:
    return on.year - born.year - ((on.month, on.day) < (born.month, born.day))


def check_candidate(data: dict, today=None) -> dict:
    """Dates of a worker that cannot be true: born in the future or under 18, a passport issued in the future,
    before the birth, or expiring before it was issued."""
    import datetime as _dt
    today = today or _dt.date.today()
    errors = {}
    born, issued, expiry = (_iso(data.get(k)) for k in ("birth_date", "passport_issue_date", "passport_expiry"))
    if born:
        if born > today:
            errors["birth_date"] = "Дата на раждане: датата е в бъдещето. Проверете годината"
        elif _years_between(born, today) < ADULT_AGE:
            age = _years_between(born, today)
            errors["birth_date"] = (f"Дата на раждане: работникът излиза на {age} {years_bg(age)} "
                                    f"(под {ADULT_AGE}). Проверете годината")
    if issued:
        if issued > today:
            errors["passport_issue_date"] = "Дата на издаване на паспорта: датата е в бъдещето"
        elif born and issued < born:
            errors["passport_issue_date"] = "Дата на издаване на паспорта: паспортът е издаден преди раждането"
    if issued and expiry and expiry <= issued:
        errors["passport_expiry"] = "Валидност на паспорта: трябва да е след датата на издаване"
    return errors


def _same(value: str, stored, key: str) -> bool:
    """The record already holds this value (spaces ignored)."""
    if not stored or key not in stored.keys():
        return False
    return value == re.sub(r"\s+", "", stored[key] or "")


def check_employer(data: dict, stored=None) -> tuple[dict, list[str]]:
    """ЕИК and ЕГН of the МОЛ go into the signed declarations: a wrong number is refused (battery D6-09), with the
    check-digit rules of the Staff Management import (sm_import.eik_valid / egn_valid). Spaces are taken out
    (stored without them). Returns (errors, warnings); a warning (the МОЛ's gender against the ЕГН) does not stop
    the save. An empty ЕГН stays allowed. A number the record already holds (`stored`: an import reports a wrong
    check digit as a warning and keeps it) is not refused again; only a new or changed one is."""
    from .sm_import import LNCH_ACCEPTED, accepted_as_lnch, egn_gender, egn_valid, eik_valid, lnch_valid
    errors, warnings = {}, []
    eik = data["eik"] = re.sub(r"\s+", "", data.get("eik") or "")
    if eik and not _same(eik, stored, "eik"):
        if not re.fullmatch(r"\d{9}|\d{13}", eik):
            errors["eik"] = "ЕИК: трябва да е 9 цифри (или 13 за клон)"
        elif not eik_valid(eik):
            errors["eik"] = "ЕИК: контролната цифра не съвпада – проверете ЕИК"
    egn = data["rep_egn"] = re.sub(r"\s+", "", data.get("rep_egn") or "")
    if egn and not _same(egn, stored, "rep_egn"):
        if not re.fullmatch(r"\d{10}", egn):
            errors["rep_egn"] = "ЕГН на МОЛ: трябва да е 10 цифри"
        elif not egn_valid(egn) and not lnch_valid(egn):
            # a foreign МОЛ has a ЛНЧ instead (other check digit, no birth date in it): either is accepted
            errors["rep_egn"] = "ЕГН на МОЛ: невалидно ЕГН или ЛНЧ (датата или контролната цифра не съвпада)"
    if egn and not _same(egn, stored, "rep_egn") and "rep_egn" not in errors and accepted_as_lnch(egn):
        # either check digit lets the number through: say which one did, so a mistyped ЕГН that happens to pass
        # as an ЛНЧ is seen (and the gender, which only an ЕГН codes, is known to be unchecked). Only for a new or
        # changed number, like the refusals above: a stored number was already shown with this notice, here or by
        # the Staff Management import, which reports it with the same text (R4-RECORDS-N2, R4REC-B)
        warnings.append("ЕГН на МОЛ: " + LNCH_ACCEPTED)
    if egn and egn_valid(egn) and data.get("rep_gender") and egn_gender(egn) != data["rep_gender"]:
        warnings.append("Полът на МОЛ не съвпада с ЕГН – проверете пола (от него зависи „Долуподписаният/ата“).")
    return errors, warnings


def check_position(data: dict, stored=None) -> dict:
    """The НКПД code is 8 digits, as the field's help says (battery D6-09). Spaces are taken out; empty is allowed;
    a code the position already holds (`stored`) is not refused again."""
    errors = {}
    nkpd = data["nkpd"] = re.sub(r"\s+", "", data.get("nkpd") or "")
    if nkpd and not _same(nkpd, stored, "nkpd") and not re.fullmatch(r"\d{8}", nkpd):
        errors["nkpd"] = "Код по НКПД: трябва да е 8 цифри (напр. 96220001)"
    return errors


_MONEY = re.compile(r"\d+(?:[.,]\d{1,2})?")


def check_case(data: dict) -> dict:
    """Contract terms that cannot go into an employment contract. Mutates data only to drop the spaces of an
    amount typed as „1 077“ (stored as „1077“)."""
    errors = {}
    cm, pm, nm = data.get("contract_months"), data.get("probation_months"), data.get("notice_months")
    if cm is not None and cm < 1:
        errors["contract_months"] = "Срок на договора: трябва да е поне 1 месец"
    if pm is not None:
        limit = max_probation(cm if cm is not None and cm >= 1 else None)
        if pm < 0 or pm > limit:
            errors["probation_months"] = (   # the unit follows the number (grammar.months_bg), as in the contract
                f"Изпитателен срок: при срок на договора {cm} {months_bg(cm)} (по-кратък от една година) е "
                f"най-много {limit} {months_bg(limit)} (Кодекс на труда, чл. 70)" if limit < MAX_PROBATION_MONTHS
                else f"Изпитателен срок: от 0 до {limit} {months_bg(limit)} (Кодекс на труда, чл. 70)")
    if nm is not None:
        if nm < 0 or nm > MAX_NOTICE_MONTHS:
            errors["notice_months"] = f"Предизвестие: от 0 до {MAX_NOTICE_MONTHS} {months_bg(MAX_NOTICE_MONTHS)}"
        elif cm is not None and cm >= 1 and nm > cm:
            errors["notice_months"] = "Предизвестие: не може да е по-дълго от срока на договора"
    if data.get("leave_days") is not None and data["leave_days"] < MIN_LEAVE_DAYS:
        errors["leave_days"] = (f"Платен годишен отпуск: поне {MIN_LEAVE_DAYS} {days_bg(MIN_LEAVE_DAYS)} "
                                f"(Кодекс на труда, чл. 155)")
    if data.get("extra_leave_days") is not None and data["extra_leave_days"] < 0:
        errors["extra_leave_days"] = "Допълнителен платен отпуск: не може да е отрицателен"
    salary = data.get("salary")
    if salary:
        compact = re.sub(r"[\s ]+", "", salary)
        if not _MONEY.fullmatch(compact) or float(compact.replace(",", ".")) <= 0:
            errors["salary"] = "Основно месечно възнаграждение: само сума по-голяма от 0, напр. 1077 или 620.20"
        else:
            data["salary"] = compact
    pay_day = data.get("pay_day")
    if pay_day and not (pay_day.isdigit() and 1 <= int(pay_day) <= 31):
        errors["pay_day"] = "Заплатата се изплаща до: число от 1 до 31"
    counts = {}
    for key, label in (("staff_count", "Брой наети служители"), ("foreign_staff_count", "От тях чужденци")):
        raw = data.get(key)
        if raw:
            if not raw.isdigit():
                errors[key] = f"{label}: само цяло число, 0 или повече"
            else:
                counts[key] = int(raw)
    if len(counts) == 2 and counts["foreign_staff_count"] > counts["staff_count"]:
        errors["foreign_staff_count"] = "От тях чужденци: не може да са повече от всички наети служители"
    signed, start = _iso(data.get("contract_date")), _iso(data.get("start_date"))
    if signed and start and start < signed:
        errors["start_date"] = "Дата на постъпване: не може да е преди датата на трудовия договор"
    return errors


_CYR = re.compile(r"[А-Яа-яЁёЀ-ӿ]")
_LAT = re.compile(r"[A-Za-z]")
# patronymic markers of a passport name (Latin): the gender they mean
_PATRONYMIC = ((re.compile(r"\b(UGLI|OGLI|OGLY|ULY|UULU)\b|(OVICH|EVICH)\b", re.I), "M"),
               (re.compile(r"\b(KIZI|QIZI|GIZI|KYZY)\b|(OVNA|EVNA|ICHNA)\b", re.I), "F"))


def candidate_warnings(data: dict) -> list[str]:
    """Things a person should look at, but that do not stop the save: a name in the wrong script, a gender that
    contradicts the patronymic, an empty gender (the documents then print „роден/а“, „г-н/г-жа“)."""
    out = []
    name_lat, name_cyr = data.get("name_lat") or "", data.get("name_cyr") or ""
    if _CYR.search(name_lat):
        out.append("Името на латиница съдържа кирилски букви (напр. „" + "".join(sorted(set(_CYR.findall(name_lat))))
                   + "“) – в паспорта всички букви са латински.")
    if _LAT.search(name_cyr):
        out.append("Името на кирилица съдържа латински букви (напр. „" + "".join(sorted(set(_LAT.findall(name_cyr))))
                   + "“) – проверете за сходни букви като e/е, a/а, o/о.")
    gender = data.get("gender") or ""
    if not gender:
        out.append("Полът не е попълнен: документите ще изпишат двете форми (роден/родена, г-н/г-жа).")
    else:
        for pattern, meant in _PATRONYMIC:
            if pattern.search(name_lat) and meant != gender:
                out.append("Полът („" + ("мъж" if gender == "M" else "жена") + "“) не съвпада с бащиното име в "
                           "паспорта – проверете пола.")
                break
    return out


def column_labels() -> dict:
    """Bulgarian names of the database columns, for screens that show a column by name (История на
    промените): the form labels, the График fields and the few link columns."""
    from . import schedule as sched
    out = {}
    for lst in (CANDIDATE, EMPLOYER, POSITION, CASE, COUNTRY):
        for f in lst:
            out.setdefault(f.name, f.label)
    out.update(dict(sched.TEXT_FIELDS + sched.DATE_FIELDS + sched.SM_DATE_FIELDS))
    out.update({"status": "Статус", "assigned_user_id": "Отговорник (№ на потребител)",
                "employer_id": "Работодател (№ в базата)", "position_id": "Длъжност (№ в базата)",
                "candidate_id": "Работник (№ в базата)", "case_type_id": "Вид случай (№ в базата)",
                "workplace_address": "Адрес на месторабота", "original_name": "Файл", "category": "Група файлове",
                "name": "Име", "is_extension": "Удължаване", "visa_type": "Тип виза",
                # a1_case_progress.status of a Стаф Мениджмънт case (case_pipeline.set_status): its own name, so
                # it is not read as the free-text „status“ note of the case
                "stage": "Етап на случая (Стаф Мениджмънт)"})
    # one column name, two meanings (battery D7-10): „entity.field“ names a form field whose label differs from the
    # plain name above, e.g. case.status is the free-text note of a case, not the worker's status. The history page
    # looks for „entity.field“ first.
    for entity, lst in (("candidate", CANDIDATE), ("employer", EMPLOYER), ("position", POSITION), ("case", CASE),
                        ("country", COUNTRY)):
        for f in lst:
            if out.get(f.name) != f.label:
                out[f"{entity}.{f.name}"] = f.label
    return out
