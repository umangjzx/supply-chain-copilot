"""Runtime settings, read from environment variables (and a local .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

try:  # python-dotenv is optional inside Databricks
    from dotenv import load_dotenv

    load_dotenv(PROJECT_ROOT / ".env")
except ImportError:  # pragma: no cover
    pass

try:  # Trust the OS certificate store (fixes antivirus/corporate HTTPS inspection). Verification stays on.
    import truststore

    truststore.inject_into_ssl()
except ImportError:  # pragma: no cover
    pass


def _env(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return value.strip() if value and value.strip() else default


def _path(value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else PROJECT_ROOT / p


@dataclass
class Settings:
    # LLM
    llm_provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "openai"))
    llm_api_key: str = field(default_factory=lambda: _env("LLM_API_KEY") or _env("OPENAI_API_KEY"))
    llm_base_url: str = field(default_factory=lambda: _env("LLM_BASE_URL"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL", "gpt-4.1-mini"))
    embedding_model: str = field(default_factory=lambda: _env("EMBEDDING_MODEL"))

    # Data
    backend: str = field(default_factory=lambda: _env("COPILOT_BACKEND", "duckdb"))
    duckdb_path: Path = field(default_factory=lambda: _path(_env("DUCKDB_PATH", "data/lakehouse.duckdb")))
    raw_dir: Path = field(default_factory=lambda: _path(_env("RAW_DATA_DIR", "data/raw")))
    docs_dir: Path = field(default_factory=lambda: _path(_env("DOCS_DIR", "data/docs")))
    catalog: str = field(default_factory=lambda: _env("DATABRICKS_CATALOG", "workspace"))
    schema: str = field(default_factory=lambda: _env("DATABRICKS_SCHEMA", "supply_chain"))
    warehouse_id: str = field(default_factory=lambda: _env("DATABRICKS_WAREHOUSE_ID"))
    vector_search_index: str = field(default_factory=lambda: _env("VECTOR_SEARCH_INDEX"))

    # Business rules
    po_approval_threshold: float = field(
        default_factory=lambda: float(_env("PO_APPROVAL_THRESHOLD", "100000"))
    )
    agent_max_steps: int = field(default_factory=lambda: int(_env("AGENT_MAX_STEPS", "10")))
    currency: str = "INR"

    @property
    def rag_cache_path(self) -> Path:
        return self.duckdb_path.parent / "rag_index.npz"


def get_settings(**overrides) -> Settings:
    settings = Settings()
    for key, value in overrides.items():
        if not hasattr(settings, key):
            raise AttributeError(f"Unknown setting: {key}")
        setattr(settings, key, value)
    return settings
