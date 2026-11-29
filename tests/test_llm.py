"""LLM qatlami testlari. Haqiqiy API chaqiruvi yo'q: httpx.MockTransport ishlatiladi."""
import json

import httpx
import pytest

from app.config import Settings
from app.llm.anthropic_client import AnthropicClient
from app.llm.base import LLMClient, LLMPermanentError, LLMTransientError, make_client
from app.llm.gemini_client import GeminiClient
from app.llm.openai_client import OpenAIClient, supports_reasoning
from app.llm.prompt import SYSTEM_PROMPT, build_user_message
from app.schema import Category, Extraction

TODAY = "2026-11-28"
ARGS = dict(text="Toshkentga Frontend Developer kerak. Oylik 1.5k$. Aloqa: @hr_uz", links=["https://forms.gle/x"],
            source="ishmi_ish", today=TODAY)

GOOD = {
    "is_vacancy": True,
    "is_suspicious": False,
    "suspicious_reason": None,
    "vacancies": [{
        "title": "Frontend Developer", "category": "it", "level": None, "company": None,
        "salary_from": 1500, "salary_to": 1500, "salary_currency": "USD", "salary_negotiable": False,
        "city": "Toshkent", "address": None, "landmark": None, "work_format": None, "employment_type": None,
        "schedule": None, "experience": None, "requirements": ["React"], "responsibilities": [], "conditions": [],
        "phones": [], "telegram_contacts": ["@hr_uz"], "emails": [], "apply_links": ["https://forms.gle/x"],
        "deadline": None,
    }],
}
GOOD_JSON = json.dumps(GOOD)


class Recorder:
    """MockTransport: so'rovlarni yozib oladi, navbatdagi javobni qaytaradi."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        r = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(r, Exception):
            raise r
        return r

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self))

    def body(self, i: int = -1) -> dict:
        return json.loads(self.requests[i].content)


def _check_extraction(res):
    assert isinstance(res, Extraction)
    assert res.is_vacancy and res.vacancies[0].category is Category.it
    assert res.vacancies[0].salary_from == 1500


# ---------------- prompt ----------------

def test_prompt_static_and_user_message():
    assert TODAY not in SYSTEM_PROMPT and "{" not in SYSTEM_PROMPT  # o'zgaruvchan narsa yo'q
    for key in [c.value for c in Category]:
        assert f"- {key}:" in SYSTEM_PROMPT
    assert "LATIN" in SYSTEM_PROMPT and "NOT a contact" in SYSTEM_PROMPT
    msg = build_user_message(**ARGS)
    assert TODAY in msg and "@ishmi_ish" in msg and "Frontend Developer" in msg and "https://forms.gle/x" in msg
    assert "(yo'q)" in build_user_message(text="x", links=[], source="@a", today=TODAY)


# ---------------- anthropic ----------------

def a_msg(stop="end_turn", text=GOOD_JSON, thinking=True):
    content = [{"type": "thinking", "thinking": "o'ylayapman", "signature": "sig"}] if thinking else []
    if text is not None:
        content.append({"type": "text", "text": text})
    return httpx.Response(200, json={
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-haiku-5-5", "content": content,
        "stop_reason": stop, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 10},
    })


def a_err(status, etype="api_error", msg="xato"):
    return httpx.Response(status, json={"type": "error", "error": {"type": etype, "message": msg}})


def a_client(rec, model="claude-haiku-5-5", effort="low"):
    return AnthropicClient(api_key="test", model=model, effort=effort, http_client=rec.client(), max_retries=0)


async def test_anthropic_success_and_payload():
    rec = Recorder(a_msg())
    res = await a_client(rec).extract(**ARGS)
    _check_extraction(res)
    req = rec.requests[0]
    assert req.url.path == "/v1/messages" and req.method == "POST"
    body = rec.body()
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert body["system"][0]["text"] == SYSTEM_PROMPT and TODAY not in json.dumps(body["system"])
    assert TODAY in body["messages"][0]["content"]
    assert body["max_tokens"] == 8000
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["output_config"]["format"]["schema"]["additionalProperties"] is False
    assert body["output_config"]["effort"] == "low"
    for k in ("temperature", "top_p", "top_k", "tools", "thinking"):
        assert k not in body
    assert not any(isinstance(m["content"], list) for m in body["messages"])  # faqat matn, rasm yo'q


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
async def test_anthropic_bad_stop_reason_permanent(stop):
    with pytest.raises(LLMPermanentError):
        await a_client(Recorder(a_msg(stop=stop, text='{"is_vac'))).extract(**ARGS)


@pytest.mark.parametrize("status,exc", [
    (429, LLMTransientError), (529, LLMTransientError), (503, LLMTransientError), (500, LLMTransientError),
    (400, LLMPermanentError), (401, LLMPermanentError), (404, LLMPermanentError),
])
async def test_anthropic_status_mapping(status, exc):
    with pytest.raises(exc):
        await a_client(Recorder(a_err(status))).extract(**ARGS)


async def test_anthropic_network_error_transient():
    rec = Recorder(httpx.ConnectError("ulanib bo'lmadi"))
    with pytest.raises(LLMTransientError):
        await a_client(rec).extract(**ARGS)


async def test_anthropic_invalid_json_permanent():
    with pytest.raises(LLMPermanentError):
        await a_client(Recorder(a_msg(text='{"is_vacancy": "ha"}'))).extract(**ARGS)
    with pytest.raises(LLMPermanentError):
        await a_client(Recorder(a_msg(text=None))).extract(**ARGS)


async def test_anthropic_effort_fallback():
    rec = Recorder(a_err(400, "invalid_request_error", "output_config.effort: not supported for this model"), a_msg())
    cl = a_client(rec)
    _check_extraction(await cl.extract(**ARGS))
    assert rec.body(0)["output_config"]["effort"] == "low"
    assert "effort" not in rec.body(1)["output_config"]
    assert len(rec.requests) == 2


# ---------------- openai ----------------

def o_resp(text=GOOD_JSON, status="completed", refusal=None, incomplete=None):
    content = [{"type": "refusal", "refusal": refusal}] if refusal else [
        {"type": "output_text", "text": text, "annotations": []}]
    return httpx.Response(200, json={
        "id": "resp_1", "object": "response", "created_at": 0, "model": "gpt-5-mini", "status": status,
        "incomplete_details": {"reason": incomplete} if incomplete else None,
        "output": [
            {"type": "reasoning", "id": "rs_1", "summary": []},
            {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed", "content": content},
        ],
        "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
    })


def o_err(status, msg="xato"):
    return httpx.Response(status, json={"error": {"message": msg, "type": "invalid_request_error", "code": None}})


def o_client(rec, model="gpt-5-mini", effort="low"):
    return OpenAIClient(api_key="test", model=model, effort=effort, http_client=rec.client(), max_retries=0)


async def test_openai_success_and_payload():
    rec = Recorder(o_resp())
    _check_extraction(await o_client(rec).extract(**ARGS))
    assert rec.requests[0].url.path == "/v1/responses"
    body = rec.body()
    assert body["instructions"] == SYSTEM_PROMPT and TODAY in body["input"]
    fmt = body["text"]["format"]
    assert fmt["type"] == "json_schema" and fmt["strict"] is True
    vac = fmt["schema"]["$defs"]["Vacancy"]
    assert vac["additionalProperties"] is False and set(vac["required"]) == set(vac["properties"])
    assert body["reasoning"] == {"effort": "low"}
    assert body["max_output_tokens"] == 8000 and "temperature" not in body


async def test_openai_no_reasoning_for_non_reasoning_model():
    rec = Recorder(o_resp())
    await o_client(rec, model="gpt-4.1-mini").extract(**ARGS)
    assert "reasoning" not in rec.body()
    assert supports_reasoning("gpt-5-mini") and supports_reasoning("o4-mini")
    assert supports_reasoning("gpt-5.6-luna") and supports_reasoning("gpt-6-luna")
    assert not supports_reasoning("gpt-5-chat-latest") and not supports_reasoning("gpt-4o-mini")


async def test_openai_refusal_and_incomplete_permanent():
    with pytest.raises(LLMPermanentError, match="bosh tortdi"):
        await o_client(Recorder(o_resp(refusal="Kechirasiz"))).extract(**ARGS)
    with pytest.raises(LLMPermanentError):
        await o_client(Recorder(o_resp(text='{"is_vacancy": tr', status="incomplete",
                                       incomplete="max_output_tokens"))).extract(**ARGS)
    with pytest.raises(LLMPermanentError, match="to'liq emas"):
        await o_client(Recorder(o_resp(status="incomplete", incomplete="max_output_tokens"))).extract(**ARGS)


@pytest.mark.parametrize("status,exc", [
    (429, LLMTransientError), (503, LLMTransientError), (500, LLMTransientError),
    (400, LLMPermanentError), (401, LLMPermanentError),
])
async def test_openai_status_mapping(status, exc):
    with pytest.raises(exc):
        await o_client(Recorder(o_err(status))).extract(**ARGS)


async def test_openai_network_error_transient():
    with pytest.raises(LLMTransientError):
        await o_client(Recorder(httpx.ReadTimeout("vaqt tugadi"))).extract(**ARGS)


async def test_openai_reasoning_fallback():
    rec = Recorder(o_err(400, "Unsupported parameter: 'reasoning.effort' is not supported with this model."), o_resp())
    _check_extraction(await o_client(rec).extract(**ARGS))
    assert "reasoning" in rec.body(0) and "reasoning" not in rec.body(1)


# ---------------- gemini ----------------

def g_resp(text=GOOD_JSON, finish="STOP", block=None):
    data: dict = {"candidates": [{"content": {"role": "model", "parts": [
        {"text": "o'ylash", "thought": True}, {"text": text}]}, "finishReason": finish}]}
    if block:
        data = {"promptFeedback": {"blockReason": block}}
    return httpx.Response(200, json=data)


def g_err(status, st="INVALID_ARGUMENT", msg="xato"):
    return httpx.Response(status, json={"error": {"code": status, "message": msg, "status": st}})


def _norm(d: dict) -> dict:
    return {k.replace("_", "").lower(): v for k, v in d.items()}


def g_client(rec, model="gemini-flash-latest", effort="low"):
    return GeminiClient(api_key="test", model=model, effort=effort, http_client=rec.client())


async def test_gemini_success_and_payload():
    rec = Recorder(g_resp())
    _check_extraction(await g_client(rec).extract(**ARGS))
    req = rec.requests[0]
    assert req.url.path.endswith("/models/gemini-flash-latest:generateContent")
    body = rec.body()
    gc = body["generationConfig"]
    assert gc["responseMimeType"] == "application/json"
    assert gc["responseSchema"]["type"] == "OBJECT"
    # SDK ichki kalitlarni snake_case yuboradi (API ikkalasini ham qabul qiladi)
    assert _norm(gc["thinkingConfig"]) == {"thinkinglevel": "LOW"}
    assert gc["maxOutputTokens"] == 8000 and "temperature" not in gc
    assert body["systemInstruction"]["parts"][0]["text"] == SYSTEM_PROMPT
    assert TODAY in body["contents"][0]["parts"][0]["text"]


async def test_gemini_25_uses_budget():
    rec = Recorder(g_resp())
    await g_client(rec, model="gemini-2.5-flash").extract(**ARGS)
    assert _norm(rec.body()["generationConfig"]["thinkingConfig"]) == {"thinkingbudget": 512}


@pytest.mark.parametrize("finish", ["MAX_TOKENS", "SAFETY", "PROHIBITED_CONTENT"])
async def test_gemini_bad_finish_permanent(finish):
    with pytest.raises(LLMPermanentError):
        await g_client(Recorder(g_resp(finish=finish))).extract(**ARGS)


async def test_gemini_blocked_and_invalid_json_permanent():
    with pytest.raises(LLMPermanentError, match="bloklandi"):
        await g_client(Recorder(g_resp(block="SAFETY"))).extract(**ARGS)
    with pytest.raises(LLMPermanentError, match="sxemaga"):
        await g_client(Recorder(g_resp(text='{"is_vacancy": 1'))).extract(**ARGS)


@pytest.mark.parametrize("status,st,exc", [
    (429, "RESOURCE_EXHAUSTED", LLMTransientError), (503, "UNAVAILABLE", LLMTransientError),
    (500, "INTERNAL", LLMTransientError), (400, "INVALID_ARGUMENT", LLMPermanentError),
    (403, "PERMISSION_DENIED", LLMPermanentError),
])
async def test_gemini_status_mapping(status, st, exc):
    with pytest.raises(exc):
        await g_client(Recorder(g_err(status, st))).extract(**ARGS)


async def test_gemini_network_error_transient():
    with pytest.raises(LLMTransientError):
        await g_client(Recorder(httpx.ConnectError("ulanib bo'lmadi"))).extract(**ARGS)


async def test_gemini_thinking_fallback():
    rec = Recorder(g_err(400, msg="Thinking level is not supported for this model."), g_resp())
    _check_extraction(await g_client(rec).extract(**ARGS))
    assert "thinkingConfig" in rec.body(0)["generationConfig"]
    assert "thinkingConfig" not in rec.body(1)["generationConfig"]


# ---------------- make_client ----------------

@pytest.mark.parametrize("provider,cls,model", [
    ("anthropic", AnthropicClient, "claude-haiku-5-5"),
    ("openai", OpenAIClient, "gpt-5-mini"),
    ("gemini", GeminiClient, "gemini-flash-latest"),
])
def test_make_client(provider, cls, model):
    c = make_client(Settings(llm_provider=provider, llm_api_key="test", llm_model="", llm_effort="medium"))
    assert isinstance(c, cls) and isinstance(c, LLMClient)
    assert c.provider == provider and c.model == model and c.effort == "medium"
    c2 = make_client(Settings(llm_provider=provider, llm_api_key="test", llm_model="boshqa-model"))
    assert c2.model == "boshqa-model"


def test_make_client_unknown_provider():
    with pytest.raises(ValueError):
        make_client(Settings(llm_provider="mistral", llm_api_key="x"))
