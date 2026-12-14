"""Stage 6 of the задание: draft обосновка and ДХ with Claude, or from sentence templates without a key."""
import json
import os
from types import SimpleNamespace

import pytest

from docautomate import ai_text

POS = {"title": "Общ работник", "nkpd": "93299999", "occupation_class": "", "workplace": "гр. София",
       "reporting_line": "Управител", "obosnovka": "", "obosnovka_ext": ""}
EMP = {"name": "ТЕСТ ЕООД", "eik": "200000099", "rep_egn": "0000000000", "rep_name": "Иван Иванов Иванов"}


class FakeMessages:
    """Answers like the API. `script`: a list of (payload, stop_reason) for successive calls (pause_turn tests)."""
    def __init__(self, payload, stop_reason="end_turn", script=None):
        self.script = list(script or [(payload, stop_reason)])
        self.calls = []

    def create(self, **kw):
        self.calls.append(kw)
        payload, stop = self.script[min(len(self.calls), len(self.script)) - 1]
        if isinstance(payload, Exception):
            raise payload
        text = json.dumps(payload, ensure_ascii=False)
        return SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="text", text=text)])


def fake_client(payload=None, stop_reason="end_turn", script=None):
    msgs = FakeMessages(payload, stop_reason, script)
    return SimpleNamespace(beta=SimpleNamespace(messages=msgs)), msgs


OK4 = {"activity": "Едно.", "need": "- Две.\nДве и половина.", "recruit": "Три.", "no_limit": "Четири."}


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def test_without_key_templates_follow_the_order_of_the_zadanie():
    d = ai_text.draft("obosnovka", POS, EMP, hint="строителство на жилищни сгради", recruitment_confirmed=True)
    assert d.source == "template" and not d.warnings
    paras = d.fields["obosnovka"].split("\n")
    assert len(paras) == 4
    assert "ТЕСТ ЕООД" in paras[0] and "строителство на жилищни сгради" in paras[0] and "93299999" in paras[0]
    assert "Назначаването ще подпомогне" in paras[1]
    assert "Агенция по заетостта" in paras[2] and "не цели да ограничи" in paras[3]
    ext = ai_text.draft("obosnovka_ext", POS, EMP, recruitment_confirmed=True).fields["obosnovka_ext"].split("\n")
    assert len(ext) == 5
    assert "[Опишете основната дейност" in ext[0]  # no hint: a visible gap for staff to fill
    assert "продължаването на заетостта" in ext[1].lower() or "Продължаването на заетостта" in ext[1]
    assert "обучение" in ext[2] and "Агенция по заетостта" in ext[3] and "не цели да ограничи" in ext[4]


def test_recruitment_point_only_when_employer_confirmed():
    d = ai_text.draft("obosnovka", POS, EMP)
    paras = d.fields["obosnovka"].split("\n")
    assert len(paras) == 3 and not any("Агенция по заетостта" in p for p in paras)
    assert "пропусната" in d.warnings[0]
    ext = ai_text.draft("obosnovka_ext", POS, EMP).fields["obosnovka_ext"].split("\n")
    assert len(ext) == 4


def test_template_job_description_has_no_experience_or_education():
    d = ai_text.draft("dh", POS, EMP)
    assert set(d.fields) == set(ai_text.DH_FIELDS)
    req = d.fields["dh_requirements"].lower()
    for word in ("опит", "стаж", "образование", "квалификация"):
        assert word not in req


# The API's structured-output rules (claude-api reference, "JSON Schema Limitations"): no length or number
# limits, every object closed. A format that breaks them fails EVERY request with 400 – the fake client below
# accepts anything, so this check is what stands between us and that (it happened until 29.11.2026).
_UNSUPPORTED = ("minLength", "maxLength", "minimum", "maximum", "multipleOf", "exclusiveMinimum",
                "exclusiveMaximum")


def _schema_problems(node, path="$"):
    out = []
    if isinstance(node, dict):
        for k in _UNSUPPORTED:
            if k in node:
                out.append(f"{path}: {k}")
        for k in ("minItems", "maxItems"):
            if k in node and node[k] not in (0, 1):
                out.append(f"{path}: {k}={node[k]} (only 0 or 1 is accepted)")
        if node.get("type") == "object" and node.get("additionalProperties") is not False:
            out.append(f"{path}: object without additionalProperties: false")
        for k, v in node.items():
            out += _schema_problems(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out += _schema_problems(v, f"{path}[{i}]")
    return out


def test_every_answer_format_is_one_the_api_accepts():
    formats = {"dh": ai_text._SCHEMA_DH}
    for ext in (False, True):
        for rec in (False, True):
            formats[f"obosnovka ext={ext} recruit={rec}"] = ai_text._schema_obosnovka(ai_text.points(ext, rec))
    problems = [f"{name}: {p}" for name, f in formats.items() for p in _schema_problems(f)]
    assert not problems, "\n".join(problems)


def test_ai_obosnovka_is_one_field_per_point_and_sends_no_personal_data():
    client, msgs = fake_client(OK4)
    d = ai_text.draft("obosnovka", POS, EMP, hint="строителна фирма", client=client, recruitment_confirmed=True)
    assert d.source == "ai" and not d.warnings
    assert d.fields["obosnovka"] == "Едно.\nДве.\nДве и половина.\nТри.\nЧетири."   # a point may have 2 paragraphs
    call = msgs.calls[0]
    assert call["model"] == "claude-opus-5-5" and call["output_config"]["effort"] == "high"
    schema = call["output_config"]["format"]["schema"]
    assert list(schema["properties"]) == schema["required"] == ["activity", "need", "recruit", "no_limit"]
    assert call["system"] == ai_text._SYSTEM_OBOSNOVKA and "tools" not in call    # no site given: no web tool
    prompt = call["messages"][0]["content"]
    assert "строителна фирма" in prompt and "Общ работник" in prompt
    for secret in (EMP["eik"], EMP["rep_egn"], EMP["rep_name"]):
        assert secret not in prompt


def test_ai_extension_asks_for_five_points():
    client, msgs = fake_client({"activity": "1.", "need": "2.", "trained": "3.", "recruit": "4.", "no_limit": "5."})
    d = ai_text.draft("obosnovka_ext", POS, EMP, client=client, recruitment_confirmed=True)
    assert d.fields["obosnovka_ext"] == "1.\n2.\n3.\n4.\n5."
    assert msgs.calls[0]["output_config"]["format"]["schema"]["required"] == [
        "activity", "need", "trained", "recruit", "no_limit"]
    prompt = msgs.calls[0]["messages"][0]["content"]
    assert "удължаване" in prompt and "3. Обучен служител" in prompt and "5. Без ограничаване" in prompt


def test_a_website_in_the_notes_is_read_and_only_that_site():
    client, msgs = fake_client(OK4)
    hint = "ресторант в хотел, обектът е https://restorant-primer.example и www.example.bg."
    ai_text.draft("obosnovka", POS, EMP, hint=hint, client=client, recruitment_confirmed=True)
    tools = msgs.calls[0]["tools"]
    assert tools == [{"type": "web_fetch_20260209", "name": "web_fetch", "max_uses": ai_text.WEB_PAGES,
                      "max_content_tokens": ai_text.WEB_PAGE_TOKENS,
                      "allowed_domains": ["restorant-primer.example", "example.bg"]}]
    assert "https://restorant-primer.example" in msgs.calls[0]["messages"][0]["content"]
    assert "https://www.example.bg" in msgs.calls[0]["messages"][0]["content"]   # www.… is given as an address


def test_a_paused_website_read_is_resumed():
    client, msgs = fake_client(script=[({"partial": True}, "pause_turn"), (OK4, "end_turn")])
    d = ai_text.draft("obosnovka", POS, EMP, hint="https://example.bg", client=client, recruitment_confirmed=True)
    assert d.source == "ai" and len(msgs.calls) == 2
    second = msgs.calls[1]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant"]       # what came so far is sent back, no new text


def test_template_sentences_only_when_asked():
    client, msgs = fake_client(OK4)
    d = ai_text.draft("obosnovka", POS, EMP, client=client, recruitment_confirmed=True, template=True)
    assert d.source == "template" and msgs.calls == [] and "[Опишете" in d.fields["obosnovka"]


def test_ai_job_description_lists_become_lines():
    payload = {"dh_purpose": "Цел.", "dh_duties": ["А.", "Б."], "dh_responsibilities": ["В."],
               "dh_rights": ["Г."], "dh_requirements": ["Медицинска годност."], "dh_conditions": ["Д."]}
    client, msgs = fake_client(payload)
    d = ai_text.draft("dh", POS, EMP, client=client)
    assert d.source == "ai" and d.fields["dh_duties"] == "А.\nБ." and d.fields["dh_purpose"] == "Цел."
    assert "Без изисквания за опит" in msgs.calls[0]["messages"][0]["content"]


@pytest.mark.parametrize("payload,stop", [
    (RuntimeError("boom"), "end_turn"),
    ({**OK4, "need": "  "}, "end_turn"),                 # a point left empty
    (OK4, "refusal"),
])
def test_ai_failure_fills_nothing_and_says_why(payload, stop):
    """Client, 29.11.2026: the template used to stand in silently and was taken for the AI's text."""
    client, _ = fake_client(payload, stop)
    d = ai_text.draft("obosnovka", POS, EMP, client=client, recruitment_confirmed=True)
    assert d.source == "error" and d.fields == {}
    assert d.warnings and "AI не написа текста" in d.warnings[-1] and "не са променени" in d.warnings[-1]


def test_dotenv_loader_does_not_override(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text('# comment\nANTHROPIC_API_KEY="sk-test"\nexport OTHER_X=1\nAIRTABLE_TOKEN=keep\n', encoding="utf-8")
    monkeypatch.setenv("AIRTABLE_TOKEN", "already")
    monkeypatch.delenv("OTHER_X", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)  # teardown takes the loaded key out again (KIT-R1)
    ai_text.load_dotenv(env)
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-test" and os.environ["OTHER_X"] == "1"
    assert os.environ["AIRTABLE_TOKEN"] == "already"
    monkeypatch.delenv("OTHER_X")
    ai_text.load_dotenv(tmp_path / "missing.env")  # no file: nothing happens


def test_route_fills_from_unsaved_form_values(client):
    from tests.test_app import _employer, _id_from
    eid = _id_from(client.post("/employers/new", data=_employer("ФИРМА ООД")))
    page = client.get(f"/employers/{eid}/positions/new").get_data(as_text=True)
    assert 'data-ai="obosnovka"' in page and "AI не е включен" in page
    r = client.post(f"/employers/{eid}/positions/ai-draft", data={"kind": "obosnovka_ext", "title": "Готвач",
                                                                      "ai_recruit": "1"})
    data = r.get_json()
    assert r.status_code == 200 and data["source"] == "template"
    assert "„Готвач“" in data["fields"]["obosnovka_ext"] and len(data["fields"]["obosnovka_ext"].split("\n")) == 5
    assert client.post(f"/employers/{eid}/positions/ai-draft", data={"kind": "x"}).status_code == 400
    assert client.post("/employers/9999/positions/ai-draft", data={"kind": "dh"}).status_code == 404
