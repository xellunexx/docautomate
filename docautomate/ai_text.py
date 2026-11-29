"""Draft texts for the justification (обосновка) and the job description (ДХ) of a position.

Задание 04: the free text follows a fixed order – 4 points for the first permit (3 years),
5 points for an extension; the point on recruiting Bulgarian staff only when the employer has
confirmed it – and the job description has no experience or education requirements. With an Anthropic API key
(env ANTHROPIC_API_KEY, kept only in the local .env) the text is written by Claude; without a key it is built
from sentence templates. When the key is there but the call fails, nothing is filled and the reason is shown
(client, 29.11.2026: the template sentences used to stand in silently and looked like the AI's text). The
template is still there on purpose (`template=True`). Either way the result only fills the form: staff read it
and save.

The answer comes back in a fixed JSON format (structured outputs). The format may use only what the API
accepts – one named field per paragraph, no array length limits (a 4-item minimum made every request fail
with 400 until 29.11.2026); tests/test_ai_text.py checks every format against those rules.

Only position and company data are sent to the API, never a worker's personal data. A website address in the
staff's notes may be read by the model (web fetch, that site only), as a consultant would look it up.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

MODEL = "claude-opus-5-5"
EFFORT = "high"            # writing for the authorities: quality over speed
WEB_PAGES = 3              # pages of the given site the model may read for one text
WEB_PAGE_TOKENS = 8000     # text kept from each page (keeps the cost of a text near a few cents)
MAX_RESUMES = 4            # a long website read can pause the turn; it is resumed at most this many times

# The order of the justification (задание 04, „Обосновка | Последователност на свободния текст“).
# Each item: (key, short name, what the paragraph says). The recruitment point is written only when
# the employer has confirmed that it looked for Bulgarian staff.
P_ACTIVITY = ("activity", "Дейност", "Опишете конкретно основната дейност на фирмата: какво прави, какви "
                                     "клиенти обслужва, къде е обектът и с какво е специфична работата там "
                                     "(един абзац, 3–5 изречения).")
P_NEED = ("need", "Нужда", "Обяснете защо е необходим работник точно на тази длъжност: кога и защо "
                           "натоварването е голямо, какво конкретно ще върши работникът (4–6 задължения, написани "
                           "като изречения, не като списък) и какво става, когато хора липсват (един или два "
                           "абзаца).")
P_NEED_EXT = ("need", "Нужда", "Обяснете защо работникът е необходим и занапред точно на тази длъжност: какво "
                               "конкретно върши (4–6 задължения, написани като изречения) и какво би станало без "
                               "него; как продължаването на заетостта подпомага предприятието (един или два "
                               "абзаца).")
P_TRAINED = ("trained", "Обучен служител", "Подчертайте, че служителят вече е обучен, познава работата и "
                                           "оставането му спестява подбор и обучение на нов служител (един абзац).")
P_RECRUIT = ("recruit", "Търсене на български персонал", "Опишете предприетите действия за набиране на "
                                                          "български персонал и резултата. Факт, който не е даден "
                                                          "(къде и кога са публикувани обявите, колко кандидати е "
                                                          "имало), оставете като място за попълване в квадратни "
                                                          "скоби (един абзац).")
P_NO_LIMIT = ("no_limit", "Без ограничаване на пазара", "Посочете, че назначаването не цели да ограничи "
                                                         "достъпа до пазара на труда на български граждани "
                                                         "или граждани на други държави членки на ЕС, и завършете "
                                                         "с кратко заключение защо назначаването е необходимо "
                                                         "(един абзац).")


def points(extension: bool, recruitment_confirmed: bool = True) -> list[tuple[str, str, str]]:
    order = ([P_ACTIVITY, P_NEED_EXT, P_TRAINED, P_RECRUIT, P_NO_LIMIT] if extension
             else [P_ACTIVITY, P_NEED, P_RECRUIT, P_NO_LIMIT])
    return [p for p in order if recruitment_confirmed or p is not P_RECRUIT]


DH_FIELDS = ("dh_purpose", "dh_duties", "dh_responsibilities", "dh_rights", "dh_requirements", "dh_conditions")


@dataclass
class Draft:
    fields: dict
    source: str                      # "ai" | "template" | "error" (AI failed: nothing to fill)
    warnings: list = field(default_factory=list)


def api_key() -> str:
    return os.environ.get("ANTHROPIC_API_KEY", "").strip()


def ai_available() -> bool:
    if not api_key():
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


# ------------------------------------------------------------------ facts sent to the model / templates
def _facts(pos: dict, emp: dict, hint: str) -> dict:
    duties = [x.strip() for x in (pos.get("dh_duties") or "").splitlines() if x.strip()]
    return {
        "работодател": (emp.get("name") or "").strip(),
        "длъжност": (pos.get("title") or "").strip(),
        "код по НКПД": (pos.get("nkpd") or "").strip(),
        "клас професии": (pos.get("occupation_class") or "").strip(),
        "място на работа": (pos.get("workplace") or "").strip(),
        "пряко подчинение": (pos.get("reporting_line") or "").strip(),
        "задължения от длъжностната характеристика": duties,
        "бележки от служителя": (hint or "").strip(),
    }


_URL = re.compile(r"(?:https?://|www\.)[^\s,;„“\"'()<>]+", re.I)


def site_urls(facts: dict) -> list[str]:
    """Website addresses the staff gave in the notes or the workplace (www.… becomes https://www.…)."""
    text = " ".join(str(facts.get(k) or "") for k in ("бележки от служителя", "място на работа"))
    out = []
    for u in _URL.findall(text):
        u = u.rstrip(".")
        u = u if u.lower().startswith("http") else "https://" + u
        if u not in out:
            out.append(u)
    return out


def _web_tools(urls: list[str]) -> list:
    """The web fetch tool, limited to the given sites (subdomains included) and to a few short pages."""
    hosts = []
    for u in urls:
        h = (urlparse(u).hostname or "").lower().removeprefix("www.")
        if h and "." in h and h not in hosts:
            hosts.append(h)
    if not hosts:
        return []
    return [{"type": "web_fetch_20260209", "name": "web_fetch", "max_uses": WEB_PAGES,
             "max_content_tokens": WEB_PAGE_TOKENS, "allowed_domains": hosts[:64]}]


# ------------------------------------------------------------------ template fallback
def _title(pos):
    return (pos.get("title") or "").strip() or "[длъжност]"


def _nkpd(pos):
    n = (pos.get("nkpd") or "").strip()
    return f", код по НКПД {n}" if n else ""


def _emp(emp):
    return (emp.get("name") or "").strip() or "Дружеството"


def template_obosnovka(pos: dict, emp: dict, extension: bool, recruitment_confirmed: bool = True,
                       hint: str = "") -> str:
    t, n, e = _title(pos), _nkpd(pos), _emp(emp)
    hint = " ".join((hint or "").split()).rstrip(".")
    activity = (f"Основната дейност на дружеството е: {hint}." if hint else
                "[Опишете основната дейност на фирмата: какво произвежда, строи или обслужва и къде.]")
    text = {
        "activity": f"{e} осъществява дейност, за която е необходим постоянен персонал на длъжност „{t}“{n}. "
                    + activity,
        "need": (f"Необходимостта от работник на длъжност „{t}“ продължава да съществува, тъй като обемът и "
                 "спецификата на дейността изискват поддържането на необходимия персонал. Продължаването на "
                 "заетостта ще осигури непрекъснатост на работния процес и качеството на предоставяните услуги."
                 if extension else
                 f"За нормалното протичане на дейността дружеството се нуждае от работник на длъжност „{t}“, "
                 "който да изпълнява възложените задачи своевременно и качествено. Липсата на достатъчно "
                 "персонал затруднява организацията на работата и натоварва останалите служители. Назначаването "
                 "ще подпомогне предприятието да изпълнява поетите ангажименти в срок."),
        "trained": "Служителят вече е преминал необходимото обучение и познава организацията на работа, "
                   "технологичните процеси и изискванията за качество и безопасност. Оставането му спестява "
                   "подбор, обучение и период на адаптация на нов служител.",
        "recruit": "Дружеството е търсило подходящи работници на местния и националния пазар на труда, "
                   "включително чрез Агенция по заетостта и обяви за работа, но не е намерило български "
                   "граждани, желаещи да заемат длъжността при предложените условия.",
        "no_limit": "Назначаването на гражданин на трета държава не цели да ограничи достъпа до пазара на труда "
                    "на български граждани или на граждани на други държави членки на Европейския съюз.",
    }
    return "\n".join(text[key] for key, _, _ in points(extension, recruitment_confirmed))


def template_dh(pos: dict, emp: dict) -> dict:
    t = _title(pos)
    boss = (pos.get("reporting_line") or "").strip() or "прекия ръководител"
    return {
        "dh_purpose": f"Изпълнява дейностите на длъжност „{t}“ качествено и в срок, съгласно указанията на "
                      f"{boss} и вътрешните правила на работодателя.",
        "dh_duties": "\n".join([
            f"Изпълнява основните дейности на длъжност „{t}“ според възложените задачи.",
            "Подготвя работното място, материалите и инструментите преди започване на работа.",
            "Поддържа работното място чисто и подредено.",
            "Спазва технологията и последователността на работа.",
            f"Докладва на {boss} за възникнали проблеми и неизправности.",
        ]),
        "dh_responsibilities": "\n".join([
            "Отговаря за качественото и навременно изпълнение на възложената работа.",
            "Отговаря за опазването на поверените му материали, инструменти и оборудване.",
            "Спазва правилата за безопасност и здраве при работа и противопожарна безопасност.",
            "Спазва трудовата дисциплина и работното време.",
        ]),
        "dh_rights": "\n".join([
            "Да получава трудово възнаграждение в уговорения размер и срок.",
            "Да ползва платен годишен отпуск съгласно Кодекса на труда.",
            "Да получава необходимите лични предпазни средства и работно облекло.",
            "Да бъде информиран за условията и организацията на работа.",
        ]),
        "dh_requirements": "\n".join([
            "Медицинска годност за работа на длъжността.",
            "Познаване и спазване на правилата за безопасност и здраве при работа.",
            "Отговорност, дисциплина и умение за работа в екип.",
        ]),
        "dh_conditions": "\n".join([
            "Работата се извършва на мястото на работа, определено от работодателя, при пълно работно време.",
            "Работодателят осигурява безопасни и здравословни условия на труд.",
        ]),
    }


# ------------------------------------------------------------------ Claude
_SYSTEM = (
    "Пишеш текстове на български език за документи, които български работодател подава в дирекция "
    "„Миграция“ при наемане на гражданин на трета държава (единно разрешение за пребиваване и работа). "
    "Стилът е официален, ясен и кратък, без преувеличения и без празни фрази. Не измисляй факти, които "
    "не са дадени: числа, имена, дати, договори, клиенти, сертификати. Където фактът липсва, пиши общо. "
    "Не споменавай лични данни на работника. Не използвай Markdown, номерация или водещи символи."
)

# The justification (client, 29.11.2026: compared with ChatGPT, the text must be as concrete as a consultant's)
_SYSTEM_OBOSNOVKA = (
    "Пишеш основната част на обосновка, която български работодател подава в дирекция „Миграция“ – МВР, за да "
    "наеме гражданин на трета държава (единно разрешение за пребиваване и работа). Пишеш като опитен консултант "
    "по трудова миграция: конкретно, делово и убедително, на правилен официален български език.\n\n"
    "Как изглежда добрата обосновка:\n"
    "- Дейността на фирмата е описана конкретно: какво прави, какви клиенти обслужва, къде е обектът, с какво е "
    "специфична работата там. Ако в данните има адрес на сайт, прочети го с инструмента web_fetch (началната "
    "страница и при нужда още една-две) и използвай само това, което пише там.\n"
    "- Нуждата е обяснена с реалната работа: кога и защо натоварването е голямо, какво точно ще прави "
    "работникът (4–6 конкретни задължения, написани като изречения, не като списък) и какво се случва, когато "
    "хора липсват.\n"
    "- Без общи фрази, които стават за всяка фирма (напр. „изпълнява възложените задачи своевременно и "
    "качествено“).\n\n"
    "Правила:\n"
    "- Не измисляй факти: числа, години, клиенти, договори, сертификати, обяви, имена. Използвай само дадените "
    "данни и прочетеното от сайта. Общоизвестното за такъв вид дейност (напр. че ресторант приготвя храна, а "
    "склад приема и експедира стоки) е позволено.\n"
    "- Не давай обещания от името на работодателя, които не са в данните (заплата, условия на труд, бъдещи "
    "действия), и не преувеличавай (без „многократно“, „изключително“ и сравнения, които не са дадени).\n"
    "- Когато за една точка трябва факт, който липсва (напр. къде и кога са публикувани обяви), напиши място за "
    "попълване в квадратни скоби, напр. [посочете къде и кога са публикувани обявите]. Не пиши такива места "
    "другаде.\n"
    "- Без лични данни на работника, без заглавие, обръщение, дата и подпис – те са в бланката.\n"
    "- Без Markdown, номерация и водещи символи. Всеки абзац е обикновен текст; два абзаца в една точка се "
    "разделят с нов ред."
)


def _schema_obosnovka(pts) -> dict:
    """One named text field per point of the задание, in its order. The API accepts this form (array length
    limits are not supported, see the module docstring); `required` guarantees every point is written."""
    return {
        "type": "object",
        "properties": {key: {"type": "string", "description": f"{name}: {what}"} for key, name, what in pts},
        "required": [key for key, _, _ in pts],
        "additionalProperties": False,
    }


_SCHEMA_DH = {
    "type": "object",
    "properties": {
        "dh_purpose": {"type": "string"},
        "dh_duties": {"type": "array", "items": {"type": "string"}},
        "dh_responsibilities": {"type": "array", "items": {"type": "string"}},
        "dh_rights": {"type": "array", "items": {"type": "string"}},
        "dh_requirements": {"type": "array", "items": {"type": "string"}},
        "dh_conditions": {"type": "array", "items": {"type": "string"}},
    },
    "required": list(DH_FIELDS),
    "additionalProperties": False,
}


def _prompt_obosnovka(facts: dict, extension: bool, recruitment_confirmed: bool) -> str:
    pts = points(extension, recruitment_confirmed)
    order = "\n".join(f"{i}. {name}: {what}" for i, (_, name, what) in enumerate(pts, 1))
    kind = ("удължаване на единно разрешение (служителят вече работи при работодателя)" if extension
            else "първоначално единно разрешение за 3 години")
    urls = site_urls(facts)
    site = (f"\n\nСайт за прочитане: {', '.join(urls)}" if urls else "")
    return (
        f"Напиши основната част на обосновка за {kind}. Бланката вече съдържа заглавие, данни "
        "за работодателя и работника, обръщение „Г-н/г-жо Директор,“, дата и подпис, затова "
        "не ги повтаряй.\n\n"
        f"Точките са {len(pts)}, по едно поле във формата на отговора, в този ред:\n{order}\n\n"
        f"Данни (празно = няма данни):\n{json.dumps(facts, ensure_ascii=False, indent=1)}{site}"
    )


def _prompt_dh(facts: dict) -> str:
    return (
        "Напиши съдържанието на длъжностна характеристика по разделите на бланката:\n"
        "dh_purpose – I. Основна цел на длъжността (един абзац, 1–2 изречения);\n"
        "dh_duties – II. Основни трудови задължения (6–10 точки);\n"
        "dh_responsibilities – III. Отговорности (4–6 точки);\n"
        "dh_rights – IV. Права (3–5 точки);\n"
        "dh_requirements – V. Изисквания за заемане на длъжността (2–4 точки). Без изисквания за опит, "
        "стаж, образование, квалификация, специалност или език; например медицинска годност, спазване на "
        "правилата за безопасност, лични качества;\n"
        "dh_conditions – VI. Условия на труд (1–3 абзаца).\n"
        "Всяка точка е едно изречение, без номер и без водещ символ.\n\n"
        f"Данни (празно = няма данни):\n{json.dumps(facts, ensure_ascii=False, indent=1)}"
    )


def _ask(prompt: str, schema: dict, client=None, system: str = _SYSTEM, tools=None) -> dict:
    import anthropic
    client = client or anthropic.Anthropic(api_key=api_key(), timeout=300.0, max_retries=2)
    messages = [{"role": "user", "content": prompt}]
    kw = dict(model=MODEL, max_tokens=16000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
              system=system, output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": schema}})
    if tools:
        kw["tools"] = tools
    for _ in range(MAX_RESUMES + 1):
        resp = client.beta.messages.create(messages=messages, **kw)
        if resp.stop_reason != "pause_turn":
            break
        # reading the website paused the turn: send back what came so far, the server continues from there
        messages = messages + [{"role": "assistant", "content": resp.content}]
    else:
        raise RuntimeError("AI не довърши (четенето на сайта отне твърде дълго).")
    if resp.stop_reason == "refusal":
        raise RuntimeError("AI отказа да напише текста.")
    if resp.stop_reason == "max_tokens":
        raise RuntimeError("AI текстът се отряза (твърде дълъг).")
    text = next((b.text for b in reversed(resp.content) if b.type == "text"), "")
    return json.loads(text)


def _clean(s) -> str:
    s = " ".join(str(s or "").split())
    return s.lstrip("-•*–— ").strip()


def _paragraphs(s) -> list[str]:
    """A point may hold two paragraphs separated by a new line; each is cleaned on its own."""
    return [x for x in (_clean(line) for line in str(s or "").splitlines()) if x]


def _ai_reason(exc: Exception) -> str:
    try:
        import anthropic
    except ImportError:  # pragma: no cover
        return str(exc)
    if isinstance(exc, anthropic.AuthenticationError):
        return "AI не приема ключа – обърнете се към супер юзъра"
    if isinstance(exc, anthropic.RateLimitError):
        return "AI е претоварен, опитайте след минута"
    if isinstance(exc, anthropic.APIConnectionError):
        return "няма връзка с AI (интернет)"
    if isinstance(exc, anthropic.APIStatusError):
        return f"грешка от AI ({exc.status_code})"
    return str(exc) or exc.__class__.__name__


def draft(kind: str, pos: dict, emp: dict, hint: str = "", client=None,
          recruitment_confirmed: bool = False, template: bool = False) -> Draft:
    """kind: 'obosnovka' | 'obosnovka_ext' | 'dh'. Returns form field values to fill in.
    With AI configured, a failed call returns source "error" and no fields (nothing is filled); the template
    sentences come only without AI or when asked for (template=True)."""
    if kind not in ("obosnovka", "obosnovka_ext", "dh"):
        raise ValueError(kind)
    extension = kind == "obosnovka_ext"
    warnings = []
    if kind != "dh" and not recruitment_confirmed:
        warnings.append("Точката за търсене на български персонал е пропусната, защото работодателят не я е "
                        "потвърдил. Ако е потвърдил, отметнете полето и напишете текста пак.")
    if not (pos.get("title") or "").strip():
        warnings.append("Попълнете „Длъжност“ – без нея текстът е много общ.")
    if not template and (client is not None or ai_available()):
        facts = _facts(pos, emp, hint)
        try:
            if kind == "dh":
                data = _ask(_prompt_dh(facts), _SCHEMA_DH, client)
                fields = {"dh_purpose": _clean(data["dh_purpose"])}
                for k in DH_FIELDS[1:]:
                    fields[k] = "\n".join(x for x in (_clean(i) for i in data[k]) if x)
            else:
                pts = points(extension, recruitment_confirmed)
                data = _ask(_prompt_obosnovka(facts, extension, recruitment_confirmed), _schema_obosnovka(pts),
                            client, system=_SYSTEM_OBOSNOVKA, tools=_web_tools(site_urls(facts)))
                parts = {key: _paragraphs(data.get(key)) for key, _, _ in pts}
                empty = [name for key, name, _ in pts if not parts[key]]
                if empty:
                    raise RuntimeError("AI не написа точка " + ", ".join(f"„{n}“" for n in empty) + ".")
                fields = {kind: "\n".join(x for key, _, _ in pts for x in parts[key])}
            return Draft(fields, "ai", warnings)
        except Exception as exc:  # the reason is shown; the form is not filled with sentences that look finished
            warnings.append(f"AI не написа текста ({_ai_reason(exc)}). Полетата не са променени – опитайте пак "
                            "или попълнете с готови изречения.")
            return Draft({}, "error", warnings)
    elif not template and api_key():
        warnings.append("Пакетът за AI не е инсталиран на сървъра. Текстът е от готови изречения.")
    if kind == "dh":
        return Draft(template_dh(pos, emp), "template", warnings)
    return Draft({kind: template_obosnovka(pos, emp, extension, recruitment_confirmed, hint)}, "template", warnings)


def load_dotenv(path) -> None:
    """Read KEY=VALUE lines from a local .env into os.environ (existing variables win)."""
    try:
        text = open(path, encoding="utf-8-sig").read()
    except OSError:
        return
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip().removeprefix("export ").strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        if k and k not in os.environ:
            os.environ[k] = v
