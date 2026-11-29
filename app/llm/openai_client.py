"""OpenAI mijozi: Responses API + responses.parse(text_format=Extraction) (strict structured outputs)."""
import logging
import re

import openai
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
# Reasoning modellar: o-seriya va gpt-5 dan yuqori (gpt-*-chat-* bundan mustasno)
_REASONING_RE = re.compile(r"^(o\d|gpt-([5-9]|\d{2,}))")


def supports_reasoning(model: str) -> bool:
    m = model.lower()
    return bool(_REASONING_RE.match(m)) and "chat" not in m


class OpenAIClient:
    provider = "openai"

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
        self._send_effort = self.effort is not None and supports_reasoning(model)
        self._sdk = openai.AsyncOpenAI(
            api_key=api_key, max_retries=max_retries, timeout=timeout, http_client=http_client
        )

    def build_request(self, user_message: str) -> dict:
        """responses.parse uchun argumentlar (temperature yo'q)."""
        req: dict = {
            "model": self.model,
            "instructions": SYSTEM_PROMPT,  # o'zgarmas prefiks: avtomatik prompt kesh
            "input": user_message,
            "text_format": Extraction,
            "max_output_tokens": MAX_TOKENS,
            "store": False,
            "prompt_cache_key": "hr-vakansiya-extract",
        }
        if self._send_effort:
            req["reasoning"] = {"effort": self.effort}
        return req

    async def _parse(self, user_message: str):
        try:
            return await self._sdk.responses.parse(**self.build_request(user_message))
        except openai.BadRequestError as e:
            # Model reasoning'ni qo'llamasa: bir marta reasoning'siz qayta yuboramiz
            if self._send_effort and "reasoning" in str(e).lower():
                log.warning("Model %s reasoning.effort qabul qilmadi, usiz davom etamiz", self.model)
                self._send_effort = False
                return await self._sdk.responses.parse(**self.build_request(user_message))
            raise

    async def extract(self, *, text: str, links: list[str], source: str, today: str) -> Extraction:
        user_message = build_user_message(text=text, links=links, source=source, today=today)
        try:
            resp = await self._parse(user_message)
        except (openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError) as e:
            raise LLMTransientError(f"OpenAI vaqtinchalik xato: {e}") from e
        except openai.APIStatusError as e:
            if is_transient_status(e.status_code):
                raise LLMTransientError(f"OpenAI vaqtinchalik xato ({e.status_code}): {e}") from e
            raise LLMPermanentError(f"OpenAI xatosi ({e.status_code}): {e}") from e
        except (pydantic.ValidationError, ValueError) as e:
            # SDK javobni parse qilishda yiqildi (to'liq bo'lmagan yoki noto'g'ri JSON)
            raise LLMPermanentError(f"OpenAI: javob sxemaga mos emas: {e}") from e
        except openai.OpenAIError as e:
            raise LLMPermanentError(f"OpenAI xatosi: {e}") from e

        if resp.status == "incomplete":
            reason = resp.incomplete_details.reason if resp.incomplete_details else None
            raise LLMPermanentError(f"OpenAI: javob to'liq emas ({reason})")
        if resp.status == "failed":
            msg = resp.error.message if getattr(resp, "error", None) else ""
            raise LLMPermanentError(f"OpenAI: so'rov bajarilmadi: {msg}")

        for item in resp.output:
            if item.type == "message":
                for c in item.content:
                    if c.type == "refusal":
                        raise LLMPermanentError(f"OpenAI: model javob berishdan bosh tortdi: {c.refusal}")

        parsed = resp.output_parsed
        if parsed is None:
            raise LLMPermanentError(f"OpenAI: javobda strukturali natija yo'q (status={resp.status})")
        return parsed
