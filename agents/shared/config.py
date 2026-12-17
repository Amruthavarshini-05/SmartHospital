"""Agent-layer configuration (Appendix B: AOAI_*, SEARCH_*, MCP/A2A URLs, safety and cost limits)."""
from __future__ import annotations

from functools import lru_cache

from common.config import Settings


class AgentSettings(Settings):
    # Azure OpenAI (your Foundry resource, e.g. Amrutha-foundry)
    AOAI_ENDPOINT: str = ""
    AOAI_API_KEY: str = ""            # leave empty on Azure to use managed identity
    AOAI_API_VERSION: str = "2024-10-21"
    CHAT_DEPLOYMENT: str = "gpt-4.1-mini"
    EMBED_DEPLOYMENT: str = "text-embedding-ada-002"
    LLM_TEMPERATURE: float = 0.1

    # Azure AI Search (RAG). Empty -> local in-memory index over agents/rag/knowledge
    SEARCH_ENDPOINT: str = ""
    SEARCH_API_KEY: str = ""
    SEARCH_INDEX: str = "hospital-knowledge"

    # Foundry Agent Service (one hosted agent)
    FOUNDRY_PROJECT_ENDPOINT: str = ""
    FOUNDRY_AGENT_ID: str = ""
    USE_FOUNDRY_BILLING_AGENT: bool = False

    # Safety and cost limits
    MAX_TOKENS_PER_REQUEST: int = 900
    DAILY_TOKEN_BUDGET: int = 300000   # per agent
    APPROVAL_TIMEOUT_MIN: int = 240

    # Agent hosting
    AGENTS_ENABLED: str = "all"        # or comma list, e.g. "triage,lab_results"
    PROMETHEUS_URL: str = ""

    @property
    def llm_enabled(self) -> bool:
        return bool(self.AOAI_ENDPOINT and self.CHAT_DEPLOYMENT)


@lru_cache
def agent_settings() -> AgentSettings:
    return AgentSettings()
