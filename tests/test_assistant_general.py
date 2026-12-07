"""Tests for the wider "Ask AP Air" (docs/assistant.md, 27 Oct 2026): general questions from
the sourced knowledge base, the "Source:" line, the data/general model choice, and the number
check on JSON lists. Scripted models: no Ollama needed.

Run: .venv/bin/python -m pytest tests/test_assistant_general.py
"""

from types import SimpleNamespace as NS

import pytest

from backend.services.assistant import chat as ch
from backend.services.assistant import kb
from backend.services.assistant import llm as lm
from tests.test_assistant import NOW, tools

WHO = {"doc": "standards_policy.md", "title": "WHO air quality guidelines (2021)",
       "text": "WHO's 2021 guideline levels: PM2.5 5 µg/m³ yearly and 15 µg/m³ over 24 hours.",
       "source": "WHO Global Air Quality Guidelines (2021)"}  # fmt: skip


class KB:
    def __init__(self, hits):
        self.hits = hits

    def search(self, q, k=4):
        return self.hits


def service(replies, hits=(WHO,), general=None):
    def factory(loc, lang):
        t = tools(lang=lang)
        t.kb = KB(list(hits))
        return t

    return ch.ChatService(lm.ScriptedLLM(replies), factory, now=lambda: NOW,
                          llm_general=general, places=ch.AP_PLACES)  # fmt: skip


def test_every_knowledge_note_section_has_a_source():
    chunks = kb.load_chunks()
    notes = [
        c
        for c in chunks
        if c["doc"]
        in ("pollution_basics.md", "health_protection.md", "standards_policy.md")
    ]
    assert len(notes) >= 25
    intro = {"Air pollution basics — knowledge base for \"Ask AP Air\"", "Health and protection — knowledge base for \"Ask AP Air\"",
             "Standards and government programmes — knowledge base for \"Ask AP Air\""}  # fmt: skip
    for c in notes:
        if c["title"] in intro:
            continue
        assert not c["source"].startswith("AP Air Quality project notes"), c["title"]
        assert c["text"].endswith(f"(Source: {c['source']})")
    assert all(c.get("source") for c in chunks)  # project docs are named too


def test_general_answer_cites_the_knowledge_base_and_gets_a_source_line():
    out = service([lm.Reply(content="WHO advises at most 15 µg/m³ of PM2.5 over 24 hours [standards_policy.md].")]).answer(
        [{"role": "user", "content": "What is the WHO safe limit for PM2.5?"}])  # fmt: skip
    assert out["numbers_checked"] and "15 µg/m³" in out["answer"]
    assert (
        "[standards_policy.md]" not in out["answer"]
    )  # the citation became the source line
    assert out["answer"].endswith("Source: WHO Global Air Quality Guidelines (2021).")
    assert out["sources"] == ["standards_policy.md"]


def test_numbers_from_memory_are_removed_even_in_general_answers():
    out = service(
        [
            lm.Reply(content="WHO advises 25 µg/m³ [standards_policy.md]."),
            lm.Reply(content="WHO advises 25 µg/m³."),
        ]
    ).answer([{"role": "user", "content": "WHO limit for PM2.5?"}])
    assert "25" not in out["answer"] and not out["numbers_checked"]


def test_source_line_has_each_source_once():
    a = {
        "doc": "health_protection.md",
        "source": "MoHFW / NCDC, air pollution health advisory (2025).",
    }
    line = ch.source_line("Rest indoors.", [a, dict(a, doc="x.md")], [], [])
    assert (
        line.endswith("Source: MoHFW / NCDC, air pollution health advisory (2025).")
        and ".;" not in line
    )


def test_greetings_and_refusals_have_no_source_line_or_tools():
    out = service([lm.Reply(content="Hello! Ask me about the air in Andhra Pradesh, e.g. 'Is it safe to jog now?'")]).answer(
        [{"role": "user", "content": "Hi!"}])  # fmt: skip
    assert "Source" not in out["answer"] and out["tool_calls"] == []


def test_data_answers_name_the_station_data_and_cams_and_links_are_removed():
    out = service(
        [
            ch_call("air_now", place="Vijayawada"),
            lm.Reply(
                content="Satisfactory now, model estimate (CAMS). See [The Hindu](https://example.org/a) "
                "or https://example.org/b."
            ),
        ]
    ).answer([{"role": "user", "content": "Air in Vijayawada now?"}])
    a = out["answer"]
    assert "http" not in a and "The Hindu" in a
    assert a.rstrip().endswith(
        "Source: CPCB/APPCB stations (our map); CAMS model estimate (Copernicus), not a measurement."
    )


def ch_call(name, **args):
    return lm.Reply(tool_calls=[{"id": "c1", "name": name, "arguments": args}])


def test_tool_lists_keep_their_numbers():
    # Tool results are JSON: numbers inside [...] lists must count (they were masked as
    # citations before 27 Oct 2026, so real values were replaced by "…").
    src = '{"stations": [{"latest_aqi": 34}, {"latest_aqi": 63, "time": "3 Aug 2026, 16:00 IST"}]}'
    assert ch.ungrounded("AQI 34 and 63 at 16:00 IST [faq.md].", [src]) == []
    assert ch.ungrounded("AQI 99 [faq.md].", [src]) == ["99"]


@pytest.mark.parametrize(("q", "data"), [
    ("What's the air quality in Visakhapatnam right now?", True),
    ("Will the air be worse tomorrow in Tirupati?", True),
    ("Plan a route by two-wheeler from Guntur to Vijayawada.", True),
    ("What's the AQI near me?", True),
    ("Do industries in Visakhapatnam pollute the air?", True),
    ("What causes air pollution in Indian cities?", False),
    ("Do cloth masks work against pollution, or do I need an N95?", False),
    ("Hi!", False),
    ("What's the cricket score?", False),
])  # fmt: skip
def test_data_or_general_question(q, data):
    assert ch.is_data_question(q, ch.AP_PLACES) is data


def test_general_questions_go_to_the_general_model():
    general = lm.ScriptedLLM(
        [
            lm.Reply(
                content="Masks: an N95 filters fine particles [standards_policy.md]."
            )
        ]
    )
    general.name = "ollama:qwen3:14b"
    s = service(
        [
            ch_call("air_now", place="Guntur"),
            lm.Reply(content="Satisfactory (CAMS model)."),
        ],
        general=general,
    )
    out = s.answer(
        [{"role": "user", "content": "Do cloth masks work, or do I need an N95?"}]
    )
    assert out["model"] == "ollama:qwen3:14b" and out["tool_calls"] == []
    out = s.answer([{"role": "user", "content": "How is the air in Guntur now?"}])
    assert out["model"] != "ollama:qwen3:14b" and [
        c["name"] for c in out["tool_calls"]
    ] == ["air_now"]


def test_our_own_loaded_model_counts_as_room(monkeypatch):
    llm = lm.OllamaLLM("http://127.0.0.1:11435", "qwen3:14b")

    def get(url, timeout):
        body = ({"models": [{"name": "qwen3:8b", "size_vram": 6 * 2**30}]} if url.endswith("/api/ps")
                else {"models": [{"name": "qwen3:14b", "size": 9 * 2**30}]})  # fmt: skip
        return NS(json=lambda: body)

    monkeypatch.setattr(lm.httpx, "get", get)
    monkeypatch.setattr(
        lm, "gpu_free_mb", lambda: 8000
    )  # 8 GB free + our 8B (6 GB) >= 9 GB + headroom
    llm.ensure_room()
    monkeypatch.setattr(lm, "gpu_free_mb", lambda: 3000)  # another job holds the GPU
    with pytest.raises(lm.AssistantBusy):
        llm.ensure_room()


def test_a_data_question_answered_without_data_gets_one_reminder():
    s = service([lm.Reply(content="Quiet streets mean 17 % more PM2.5 [routing_city.md]."),
                 ch_call("plan_route", origin="Benz Circle", destination="Siddhartha Public School", mode="walk"),
                 lm.Reply(content="Here is the route.")])  # fmt: skip
    out = s.answer(
        [
            {
                "role": "user",
                "content": "Which route should my son walk from Benz Circle to Siddhartha Public School?",
            }
        ]
    )
    assert [c["name"] for c in out["tool_calls"]] == ["plan_route"]
    # A general question is not nudged; asking back is fine.
    g = service([lm.Reply(content="Rain washes particles out of the air.")])
    assert (
        g.answer([{"role": "user", "content": "Does rain clean the air?"}])[
            "tool_calls"
        ]
        == []
    )


def test_refusals_get_no_source_and_years_do_not_pick_sources():
    hits = kb.load_chunks()
    refusal = 'I can only help with air quality. For example, ask "What is the current AQI in Visakhapatnam?"'
    assert ch.used_hits(refusal, hits) == []
    diwali = ("Diwali crackers raised PM2.5 to 146 to 155 µg/m³ on Diwali nights in Andhra Pradesh (2023–2025), "
              "against 43 to 63 µg/m³ a week earlier, about 2.5 to 3.5 times higher.")  # fmt: skip
    docs = {h["doc"] for h in ch.used_hits(diwali, hits)}
    assert (
        "pollution_basics.md" in docs and "standards_policy.md" not in docs
    )  # "2025" alone is no source


def test_health_questions_always_get_the_cpcb_advice():
    seen = []

    def answer(system, messages):
        seen.append(messages[-1])
        return lm.Reply(
            content="Satisfactory now (CAMS model): jogging is fine for most people."
        )

    s = service(
        [
            ch_call("air_now", place="Vijayawada"),
            lm.Reply(content="Jogging is fine."),
            answer,
        ]
    )
    out = s.answer(
        [{"role": "user", "content": "Is it safe to jog now in Vijayawada?"}]
    )
    assert [c["name"] for c in out["tool_calls"]] == ["air_now", "health_advice"]
    assert (
        seen[-1]["role"] == "tool" and "Satisfactory" in seen[-1]["content"]
    )  # the model answered with the advice
    assert "General guidance, not medical advice" in out["answer"]
    # The same for an asthmatic child playing outside; not for a plain "air now" question.
    s = service(
        [
            ch_call("air_now", place="Vijayawada"),
            lm.Reply(content="Moderate."),
            lm.Reply(content="Take it easy."),
        ]
    )
    asked = s.answer(
        [
            {
                "role": "user",
                "content": "Should my asthmatic child play outside in Vijayawada today?",
            }
        ]
    )
    assert "health_advice" in [c["name"] for c in asked["tool_calls"]]
    plain = service(
        [
            ch_call("air_now", place="Guntur"),
            lm.Reply(content="Satisfactory (CAMS model)."),
        ]
    )
    assert [
        c["name"]
        for c in plain.answer(
            [{"role": "user", "content": "How is the air in Guntur now?"}]
        )["tool_calls"]
    ] == ["air_now"]
