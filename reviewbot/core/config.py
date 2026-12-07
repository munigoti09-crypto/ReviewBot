"""Configuration management for ReviewBot CLI."""

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
    _package_env = Path(__file__).resolve().parents[2] / ".env"
    if _package_env.is_file():
        load_dotenv(dotenv_path=_package_env, override=False)
except ImportError:
    pass


@dataclass
class LLMConfig:
    """Configuration for Gemini LLM provider."""
    provider: str = "gemini"
    api_key: str | None = None
    model: str = "gemini-2.5-flash"
    base_url: str | None = None
    timeout: float = 30.0
    max_retries: int = 3
    temperature: float = 0.0

    @classmethod
    def from_env(cls) -> "LLMConfig":
        """Load Gemini LLM configuration from environment variables."""
        provider = "gemini"
        api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or os.getenv("LLM_API_KEY")
        model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()
        base_url = os.getenv("GEMINI_BASE_URL")

        try:
            timeout = float(os.getenv("LLM_TIMEOUT", "30.0"))
        except ValueError:
            timeout = 30.0

        try:
            max_retries = int(os.getenv("LLM_MAX_RETRIES", "3"))
        except ValueError:
            max_retries = 3

        try:
            temperature = float(os.getenv("LLM_TEMPERATURE", "0.0"))
        except ValueError:
            temperature = 0.0

        return cls(
            provider=provider,
            api_key=api_key,
            model=model,
            base_url=base_url,
            timeout=timeout,
            max_retries=max_retries,
            temperature=temperature,
        )

    def mask_api_key(self) -> str:
        """Return masked key representation for safe logging."""
        if not self.api_key:
            return "<none>"
        if len(self.api_key) <= 8:
            return "***"
        return f"{self.api_key[:4]}...{self.api_key[-4:]}"
