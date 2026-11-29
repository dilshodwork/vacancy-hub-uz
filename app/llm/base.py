"""LLM qatlami: umumiy xatolar, protokol va make_client (TZ §6.4, §11)."""
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from app.schema import Extraction

if TYPE_CHECKING:
    from app.config import Settings

MAX_TOKENS = 8000  # thinking ham shunga kiradi
TIMEOUT_SECONDS = 120.0
TRANSIENT_STATUS = {408, 409, 429}  # + barcha 5xx (529 ham)


class LLMError(Exception):
    """LLM bilan bog'liq umumiy xato."""


class LLMTransientError(LLMError):
    """Tarmoq, 429, 5xx, 529: keyinroq qayta urinish mumkin."""


class LLMPermanentError(LLMError):
    """Refusal, max_tokens, boshqa 4xx, sxemaga mos kelmagan javob: qayta urinilmaydi."""


@runtime_checkable
class LLMClient(Protocol):
    provider: str
    model: str

    async def extract(self, *, text: str, links: list[str], source: str, today: str) -> Extraction: ...


def is_transient_status(code: int | None) -> bool:
    """HTTP status vaqtinchalikmi (429, 408, 409, 5xx)."""
    if code is None:
        return False
    return code in TRANSIENT_STATUS or code >= 500


def make_client(settings: "Settings") -> LLMClient:
    """settings.llm_provider bo'yicha mijoz. Provayder moduli kerak bo'lganda import qilinadi."""
    from app.config import DEFAULT_MODELS

    provider = (settings.llm_provider or "").strip().lower()
    model = (settings.llm_model or "").strip() or DEFAULT_MODELS.get(provider, "")
    kwargs = dict(api_key=settings.llm_api_key, model=model, effort=settings.llm_effort)
    if provider == "anthropic":
        from app.llm.anthropic_client import AnthropicClient

        return AnthropicClient(**kwargs)
    if provider == "openai":
        from app.llm.openai_client import OpenAIClient

        return OpenAIClient(**kwargs)
    if provider == "gemini":
        from app.llm.gemini_client import GeminiClient

        return GeminiClient(**kwargs)
    raise ValueError(f"LLM_PROVIDER noto'g'ri: '{settings.llm_provider}'. Mumkin: anthropic, openai, gemini")
