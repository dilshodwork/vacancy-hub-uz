"""Gemini mijozi: google-genai, response_schema=Extraction (JSON rejimi)."""
import asyncio
import logging

import httpx
import pydantic
from google import genai
from google.genai import errors, types

from app.llm.base import (
    MAX_TOKENS,
    TIMEOUT_SECONDS,
    LLMPermanentError,
    LLMTransientError,
    is_transient_status,
)
from app.llm.prompt import SYSTEM_PROMPT, build_user_message
from app.schema import Extraction

log = logging.getLogger(__name__)

_LEVELS = {"low": types.ThinkingLevel.LOW, "medium": types.ThinkingLevel.MEDIUM, "high": types.ThinkingLevel.HIGH}
# Gemini 2.5 thinking_level emas, thinking_budget (token) oladi
_BUDGETS = {"low": 512, "medium": 2048, "high": 6000}
_BAD_FINISH = {
    "MAX_TOKENS", "SAFETY", "RECITATION", "LANGUAGE", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII",
    "MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL", "OTHER",
}

try:  # aiohttp o'rnatilgan bo'lsa, SDK uni ishlatishi mumkin
    import aiohttp

    _NET_ERRORS: tuple = (httpx.TransportError, asyncio.TimeoutError, aiohttp.ClientError)
except ImportError:  # pragma: no cover
    _NET_ERRORS = (httpx.TransportError, asyncio.TimeoutError)


def thinking_config(model: str, effort: str | None) -> types.ThinkingConfig | None:
    """effort -> thinking sozlamasi. Eski (2.0/1.5) modellarga yuborilmaydi."""
    if effort not in _LEVELS:
        return None
    m = model.lower()
    if "gemini-1." in m or "gemini-2.0" in m:
        return None
    if "gemini-2.5" in m:
        return types.ThinkingConfig(thinking_budget=_BUDGETS[effort])
    return types.ThinkingConfig(thinking_level=_LEVELS[effort])


class GeminiClient:
    provider = "gemini"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        effort: str | None = "low",
        http_client: httpx.AsyncClient | None = None,
        timeout: float = TIMEOUT_SECONDS,
    ):
        self.model = model
        self.effort = effort
        self._thinking = thinking_config(model, effort)
        opts = types.HttpOptions(timeout=int(timeout * 1000), httpx_async_client=http_client)
        self._sdk = genai.Client(api_key=api_key, http_options=opts)

    def build_config(self) -> types.GenerateContentConfig:
        """Sozlama: sistem ko'rsatma, JSON sxema, thinking (temperature yo'q)."""
        return types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_schema=Extraction,
            max_output_tokens=MAX_TOKENS,
            thinking_config=self._thinking,
        )

    async def _generate(self, user_message: str):
        try:
            return await self._sdk.aio.models.generate_content(
                model=self.model, contents=user_message, config=self.build_config()
            )
        except errors.ClientError as e:
            # Model thinking sozlamasini qabul qilmasa: bir marta usiz qayta yuboramiz
            if self._thinking is not None and e.code == 400 and "thinking" in str(e).lower():
                log.warning("Model %s thinking sozlamasini qabul qilmadi, usiz davom etamiz", self.model)
                self._thinking = None
                return await self._sdk.aio.models.generate_content(
                    model=self.model, contents=user_message, config=self.build_config()
                )
            raise

    async def extract(self, *, text: str, links: list[str], source: str, today: str) -> Extraction:
        user_message = build_user_message(text=text, links=links, source=source, today=today)
        try:
            resp = await self._generate(user_message)
        except errors.APIError as e:
            if is_transient_status(e.code):
                raise LLMTransientError(f"Gemini vaqtinchalik xato ({e.code}): {e}") from e
            raise LLMPermanentError(f"Gemini xatosi ({e.code}): {e}") from e
        except _NET_ERRORS as e:
            raise LLMTransientError(f"Gemini tarmoq xatosi: {e!r}") from e

        fb = resp.prompt_feedback
        if fb is not None and fb.block_reason:
            raise LLMPermanentError(f"Gemini: so'rov bloklandi ({fb.block_reason})")
        if not resp.candidates:
            raise LLMPermanentError("Gemini: javobda nomzod yo'q")
        finish = resp.candidates[0].finish_reason
        finish_name = getattr(finish, "value", finish)
        if finish_name in _BAD_FINISH:
            raise LLMPermanentError(f"Gemini: javob to'liq emas yoki rad etildi ({finish_name})")

        if isinstance(resp.parsed, Extraction):
            return resp.parsed
        raw = resp.text  # thought qismlari .text ga kirmaydi
        if not raw or not raw.strip():
            raise LLMPermanentError(f"Gemini: javobda matn yo'q (finish_reason={finish_name})")
        try:
            return Extraction.model_validate_json(raw)
        except (pydantic.ValidationError, ValueError) as e:
            raise LLMPermanentError(f"Gemini: javob sxemaga mos emas: {e}") from e
