"""
Model factories for the desk.

Two tiers, two credentials:
  • synthesizer — the Thesys-routed C1 model. Its output IS the C1 DSL the
    frontend renders (`<content thesys="true">…`), so it must stay on Thesys.
    Auth: OPENAI_API_KEY (the Thesys `sk-th-…` key) against api.thesys.dev —
    ChatOpenAI picks this up from the env by default.
  • specialist / supervisor — cheap/fast plain-text models on real OpenAI.
    Auth: DESK_OPENAI_API_KEY (a real `sk-proj-…` key) against api.openai.com.
    This MUST be passed explicitly: if we relied on the default env lookup,
    ChatOpenAI would grab OPENAI_API_KEY (the Thesys key) and 401 on OpenAI.

Everything is env-overridable so model ids / keys can change without code edits.
"""
import os

from langchain_openai import ChatOpenAI

THESYS_BASE_URL = 'https://api.thesys.dev/v1/embed/'

# This C1 release matches the frontend's genui-sdk 0.7.x renderer.
DEFAULT_SYNTHESIZER = 'c1/openai/gpt-5.2/v-20251230'


def synthesizer_model_id() -> str:
    configured = os.getenv('SYNTHESIZER_MODEL', '').strip()
    if not configured or configured.startswith('c1/openai/gpt-5/v-'):
        return DEFAULT_SYNTHESIZER
    return configured


# Cheap tier: real OpenAI. Specialists fan out 3-wide per query, so keep it small.
SPECIALIST_MODEL = os.getenv('SPECIALIST_MODEL', 'gpt-4o-mini')
# Supervisor only classifies + routes — can be the same small model or smaller.
SUPERVISOR_MODEL = os.getenv('SUPERVISOR_MODEL', SPECIALIST_MODEL)


def _desk_api_key() -> str:
    """Return the OpenAI key for the cheap desk tier, refusing silent fallback."""
    key = os.getenv('DESK_OPENAI_API_KEY', '').strip()
    if not key:
        raise RuntimeError(
            'DESK_OPENAI_API_KEY is not set (refusing to fall back to Thesys OPENAI_API_KEY)'
        )
    return key


def make_synthesizer_model() -> ChatOpenAI:
    """Thesys-routed C1 model — emits the DSL C1Chat renders."""
    return ChatOpenAI(
        model=synthesizer_model_id(),
        base_url=THESYS_BASE_URL,
        timeout=120,
        max_retries=2,
    )


def make_specialist_model() -> ChatOpenAI:
    """Cheap plain-text model on real OpenAI for the analyst specialists."""
    return ChatOpenAI(
        model=SPECIALIST_MODEL,
        api_key=_desk_api_key(),
        timeout=60,
        max_retries=2,
    )


def make_supervisor_model() -> ChatOpenAI:
    """Cheap plain-text model on real OpenAI for routing decisions."""
    return ChatOpenAI(
        model=SUPERVISOR_MODEL,
        api_key=_desk_api_key(),
        timeout=60,
        max_retries=2,
    )
