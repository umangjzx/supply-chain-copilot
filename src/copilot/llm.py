"""LLM client factory. Every provider is reached through the OpenAI Python SDK.

LLM_PROVIDER:
* openai      - api.openai.com (or any OpenAI-compatible URL via LLM_BASE_URL: Groq, Together, Ollama...)
* azure       - Azure OpenAI / Azure AI Foundry. LLM_BASE_URL = https://<resource>.openai.azure.com,
                LLM_MODEL = your deployment name, LLM_API_KEY = the resource key
* databricks  - Databricks Foundation Model APIs / Model Serving endpoints (OpenAI-compatible)
"""

from __future__ import annotations

import os

from .config import Settings


class LLMNotConfigured(RuntimeError):
    pass


def get_llm_client(settings: Settings):
    from openai import OpenAI

    provider = settings.llm_provider.lower()
    if provider == "databricks":
        try:
            from databricks.sdk import WorkspaceClient

            return WorkspaceClient().serving_endpoints.get_open_ai_client()
        except ImportError:
            host = os.getenv("DATABRICKS_HOST", "").rstrip("/")
            token = os.getenv("DATABRICKS_TOKEN", "")
            if not host or not token:
                raise LLMNotConfigured("Set DATABRICKS_HOST and DATABRICKS_TOKEN, or install databricks-sdk.")
            return OpenAI(api_key=token, base_url=f"{host}/serving-endpoints")

    if not settings.llm_api_key:
        raise LLMNotConfigured(
            "No LLM API key. Copy .env.example to .env and set LLM_API_KEY (see README: 'Choose your LLM').")

    if provider == "azure":
        if not settings.llm_base_url:
            raise LLMNotConfigured("Set LLM_BASE_URL to your Azure OpenAI endpoint, e.g. https://<name>.openai.azure.com")
        base = settings.llm_base_url.rstrip("/")
        if not base.endswith("/openai/v1"):
            base += "/openai/v1"
        return OpenAI(api_key=settings.llm_api_key, base_url=base + "/")

    return OpenAI(api_key=settings.llm_api_key, base_url=settings.llm_base_url or None)
