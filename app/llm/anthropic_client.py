"""Anthropic (Claude) mijozi: Messages API + output_config.format (structured outputs)."""
import logging

import anthropic
import pydantic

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

_EFFORTS = {"low", "medium", "high"}
# Sxema bir marta quriladi (SDK transformi: additionalProperties=false va h.k.)
EXTRACTION_SCHEMA = anthropic.transform_schema(Extraction)


class AnthropicClient:
    provider = "anthropic"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        effort: str | None = "low",
        http_client=None,
        max_retries: int = 2,
        timeout: float = TIMEOUT_SECONDS,
    ):
        self.model = model
        self.effort = effort if effort in _EFFORTS else None
        self._send_effort = self.effort is not None
        self._sdk = anthropic.AsyncAnthropic(
            api_key=api_key, max_retries=max_retries, timeout=timeout, http_client=http_client
        )

    def build_request(self, user_message: str) -> dict:
        """messages.create uchun argumentlar (temperature va sampling yo'q)."""
        output_config: dict = {"format": {"type": "json_schema", "schema": EXTRACTION_SCHEMA}}
        if self._send_effort:
            output_config["effort"] = self.effort
        return {
            "model": self.model,
            "max_tokens": MAX_TOKENS,
            # Sistem prompt keshlanadi: o'zgaruvchan narsa bu yerda yo'q
            "system": [{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": user_message}],
            "output_config": output_config,
        }

    async def _create(self, user_message: str):
        try:
            return await self._sdk.messages.create(**self.build_request(user_message))
        except anthropic.BadRequestError as e:
            # Model effort'ni qo'llamasa: bir marta effort'siz qayta yuboramiz
            if self._send_effort and "effort" in str(e).lower():
                log.warning("Model %s effort parametrini qabul qilmadi, effort'siz davom etamiz", self.model)
                self._send_effort = False
                return await self._sdk.messages.create(**self.build_request(user_message))
            raise

    async def extract(self, *, text: str, links: list[str], source: str, today: str) -> Extraction:
        user_message = build_user_message(text=text, links=links, source=source, today=today)
        try:
            resp = await self._create(user_message)
        except (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError) as e:
            raise LLMTransientError(f"Anthropic vaqtinchalik xato: {e}") from e
        except anthropic.APIStatusError as e:
            if is_transient_status(e.status_code):
                raise LLMTransientError(f"Anthropic vaqtinchalik xato ({e.status_code}): {e}") from e
            raise LLMPermanentError(f"Anthropic xatosi ({e.status_code}): {e}") from e
        except anthropic.APIError as e:
            raise LLMPermanentError(f"Anthropic javobi noto'g'ri: {e}") from e

        stop = resp.stop_reason
        if stop == "refusal":
            raise LLMPermanentError("Anthropic: model javob berishdan bosh tortdi (refusal)")
        if stop in ("max_tokens", "model_context_window_exceeded"):
            raise LLMPermanentError(f"Anthropic: javob to'liq emas ({stop})")

        # Matn type bo'yicha o'qiladi (thinking bloklari o'tkazib yuboriladi)
        raw = "".join(b.text for b in resp.content if getattr(b, "type", None) == "text")
        if not raw.strip():
            raise LLMPermanentError(f"Anthropic: javobda matn yo'q (stop_reason={stop})")
        try:
            return Extraction.model_validate_json(raw)
        except (pydantic.ValidationError, ValueError) as e:
            raise LLMPermanentError(f"Anthropic: javob sxemaga mos emas: {e}") from e
