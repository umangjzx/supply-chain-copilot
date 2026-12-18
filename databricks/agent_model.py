"""MLflow "models from code" entry point: wraps the copilot as an MLflow ResponsesAgent so it can be
logged, evaluated, registered in Unity Catalog and served (Mosaic AI Agent Framework / Model Serving).

Logged by databricks/notebooks/04_agent_eval_deploy.py with code_paths=[src/copilot] and a model_config.
"""

import os
import uuid

import mlflow
from mlflow.models import ModelConfig
from mlflow.pyfunc import ResponsesAgent
from mlflow.types.responses import ResponsesAgentRequest, ResponsesAgentResponse

DEFAULT_CONFIG = {
    "backend": "databricks_sql",
    "llm_provider": "databricks",
    "llm_model": "databricks-meta-llama-3-3-70b-instruct",
    "catalog": "workspace",
    "schema": "supply_chain",
    "warehouse_id": "",
    "vector_search_index": "",
}
config = ModelConfig(development_config=DEFAULT_CONFIG)
ENV = {
    "COPILOT_BACKEND": "backend", "LLM_PROVIDER": "llm_provider", "LLM_MODEL": "llm_model",
    "DATABRICKS_CATALOG": "catalog", "DATABRICKS_SCHEMA": "schema",
    "DATABRICKS_WAREHOUSE_ID": "warehouse_id", "VECTOR_SEARCH_INDEX": "vector_search_index",
}
for env_name, key in ENV.items():
    value = config.get(key)
    if value:
        os.environ[env_name] = str(value)

mlflow.openai.autolog()  # trace every LLM call and tool round-trip


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return str(content or "")


class CopilotResponsesAgent(ResponsesAgent):
    def __init__(self):
        self._agent = None

    @property
    def agent(self):
        if self._agent is None:  # build lazily, inside the serving container
            from copilot.agent import build_agent

            self._agent = build_agent()
        return self._agent

    def predict(self, request: ResponsesAgentRequest) -> ResponsesAgentResponse:
        messages = []
        for item in request.input:
            data = item.model_dump() if hasattr(item, "model_dump") else dict(item)
            if data.get("role") in ("user", "assistant"):
                messages.append({"role": data["role"], "content": _text(data.get("content"))})
        result = self.agent.run(messages)
        return ResponsesAgentResponse(
            output=[self.create_text_output_item(text=result.answer, id=str(uuid.uuid4()))],
            custom_outputs={"tools_used": result.tools_used},
        )


mlflow.models.set_model(CopilotResponsesAgent())
