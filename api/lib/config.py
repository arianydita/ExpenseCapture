import os
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    supabase_url: str
    supabase_anon_key: str
    supabase_service_key: str
    llm_provider: str          # gemini | ollama | mock
    gemini_api_key: str
    gemini_model: str
    ollama_host: str
    ollama_model: str
    fx_base_url: str
    prompt_version: str = "receipt-v2"
    converter_prompt_version: str = "policy-v1"


def get_settings() -> Settings:
    return Settings(
        supabase_url=re.sub(r"/(rest|auth|storage)/v1/?$", "", os.environ.get("SUPABASE_URL", "").strip().rstrip("/")),
        supabase_anon_key=os.environ.get("SUPABASE_ANON_KEY", ""),
        supabase_service_key=os.environ.get("SUPABASE_SERVICE_ROLE_KEY", ""),
        llm_provider=os.environ.get("LLM_PROVIDER", "gemini"),
        gemini_api_key=os.environ.get("GEMINI_API_KEY", ""),
        gemini_model=os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        ollama_host=os.environ.get("OLLAMA_HOST", "http://localhost:11434"),
        ollama_model=os.environ.get("OLLAMA_MODEL", "qwen3-vl:4b-instruct"),
        fx_base_url=os.environ.get("FX_BASE_URL", "https://api.frankfurter.dev/v1"),
    )
