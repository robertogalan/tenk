"""Model access through LangChain, so the same engine runs on more than one provider."""

from dataclasses import dataclass, field
from typing import Any, TypeVar

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, SecretStr

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class ModelInfo:
    provider: str
    label: str
    input_price: float  # USD per million tokens
    output_price: float


MODELS = {
    "gemini-3.1-flash-lite": ModelInfo("google", "Gemini 3.1 Flash-Lite", 0.25, 1.50),
    "gemini-3.8-flash": ModelInfo("google", "Gemini 3.8 Flash", 1.50, 7.50),
    "claude-haiku-5-5": ModelInfo("anthropic", "Claude Haiku 5.5", 0.10, 0.50),
    "claude-sonnet-5-5": ModelInfo("anthropic", "Claude Sonnet 5.5", 2.00, 10.00),
}
KEY_NAMES = {"google": "GEMINI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}


class ModelError(RuntimeError):
    """A provider problem, worded for the user. Never contains the key."""


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def add(self, other: "Usage") -> None:
        self.calls += other.calls
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens

    def cost(self, model: str) -> float:
        info = MODELS[model]
        return (self.input_tokens * info.input_price + self.output_tokens * info.output_price) / 1_000_000


def _chat(name: str, key: SecretStr) -> BaseChatModel:
    if MODELS[name].provider == "google":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(model=name, api_key=key, temperature=0, max_retries=4, timeout=60)
    from langchain_anthropic import ChatAnthropic

    options: dict[str, Any] = {"max_tokens": 4000, "max_retries": 4, "timeout": 60}
    return ChatAnthropic(model_name=name, api_key=key, **options)


@dataclass
class Model:
    name: str
    key: SecretStr
    chat: BaseChatModel | None = field(default=None, repr=False)

    def ask(self, schema: type[T], system: str, user: str) -> tuple[T, Usage]:
        """One call that returns a validated object."""
        chat = self.chat or _chat(self.name, self.key)
        self.chat = chat
        messages = [SystemMessage(system), HumanMessage(user)]
        try:
            result: Any = chat.with_structured_output(schema, include_raw=True).invoke(messages)
        except Exception as error:
            raise ModelError(self._explain(error)) from None
        tokens = getattr(result["raw"], "usage_metadata", None) or {}
        usage = Usage(1, tokens.get("input_tokens", 0), tokens.get("output_tokens", 0))
        if result["parsed"] is None:
            raise ModelError("The model returned an answer in the wrong format. Try again.")
        return result["parsed"], usage

    def _explain(self, error: Exception) -> str:
        text = str(error).replace(self.key.get_secret_value(), "[key]").lower()
        if any(s in text for s in ("api key not valid", "invalid x-api-key", "401", "403", "permission")):
            return "The provider rejected the key. Check that it is right and active."
        if any(s in text for s in ("429", "quota", "rate limit", "resource_exhausted")):
            return "The provider says this key is over its rate limit or quota. Wait and try again."
        if "credit" in text or "billing" in text:
            return "The provider says this key has no credit left."
        return f"The model provider failed ({type(error).__name__}). Try again."
