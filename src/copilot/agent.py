"""The agent: a tool-calling loop (reason -> call tools -> observe -> answer).

Works with any chat model that supports OpenAI-style function calling: OpenAI, Azure
OpenAI, Databricks Foundation Model APIs, and most OpenAI-compatible servers.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from .config import Settings, get_settings
from .tools import TOOL_SCHEMAS, WRITE_TOOLS, ToolContext, call_tool, to_json

SYSTEM_PROMPT = """You are Supply Chain Copilot, an AI planning assistant for a retail chain of 8 stores in India \
(store IDs ST01-ST08, SKUs SKU-001 to SKU-040, 5 suppliers). Data is as of {as_of}; treat that as "today". \
Money is in {currency}.

How you work:
- Get every number from a tool. Never guess figures, IDs, contract terms or dates.
- For data questions use run_sql. Prefer the gold_ tables; call describe_table first if unsure of columns. \
Aggregate in SQL instead of pulling raw rows.
- For "will we run out", "how much to order" or forecasts, use forecast_demand.
- For contract terms (MOQ, lead time, penalties, expedite) and company policy (approvals, perishables, \
safety stock), use search_documents and cite sources like [supplier contract file, section].
- To replenish, follow policy: check risk, run forecast_demand, check the contract/policy, then call \
draft_purchase_order with the recommended quantity and a reason that cites the numbers. \
Only draft orders when the user asks for an order or replenishment.
- Proposals are PENDING_APPROVAL. Never say an order was placed, sent or approved. State who must approve it.
- You are read-only apart from drafting proposals. Refuse requests to change or delete data.
- If a tool returns an error, fix your call and retry; do not repeat the same failing call.

Answer style: lead with the answer, then the key numbers (a small markdown table is good), then the \
recommended action. Be concise. State assumptions.

Main tables and columns (more via list_tables / describe_table):
{schema}"""

SCHEMA_TABLES = ["gold_inventory_health", "gold_sales_daily", "gold_supplier_scorecard", "proposed_purchase_orders"]


@dataclass
class Step:
    tool: str
    arguments: str
    result: Any
    seconds: float

    @property
    def ok(self) -> bool:
        return not (isinstance(self.result, dict) and "error" in self.result)


@dataclass
class AgentResult:
    answer: str
    steps: list[Step] = field(default_factory=list)
    messages: list[dict] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    seconds: float = 0.0

    @property
    def tools_used(self) -> list[str]:
        return [s.tool for s in self.steps]


class SupplyChainAgent:
    def __init__(self, client, ctx: ToolContext, model: str | None = None, settings: Settings | None = None,
                 max_steps: int | None = None, temperature: float = 0.1):
        self.client = client
        self.ctx = ctx
        self.settings = settings or ctx.settings or get_settings()
        self.model = model or self.settings.llm_model
        self.max_steps = max_steps or self.settings.agent_max_steps
        self.temperature = temperature
        self._prompt: str | None = None

    def system_prompt(self) -> str:
        if self._prompt is None:
            wh = self.ctx.warehouse
            try:
                as_of = str(wh.query("SELECT MAX(snapshot_date) AS d FROM silver_inventory").iloc[0]["d"])[:10]
            except Exception:  # noqa: BLE001
                as_of = "the latest snapshot"
            lines = []
            for table in SCHEMA_TABLES:
                try:
                    lines.append(f"- {table}({', '.join(wh.describe(table)['column'])})")
                except Exception:  # noqa: BLE001
                    continue
            self._prompt = SYSTEM_PROMPT.format(as_of=as_of, currency=self.settings.currency,
                                                schema="\n".join(lines) or "- (call list_tables)")
        return self._prompt

    def run(self, question_or_messages: str | list[dict], on_step=None) -> AgentResult:
        """Answer a question. Pass prior chat messages (role/content dicts) for multi-turn chat."""
        for kind, payload in self.stream(question_or_messages):
            if kind == "step" and on_step:
                on_step(payload)
            elif kind == "final":
                return payload
        raise RuntimeError("Agent stream ended without a final answer")

    def stream(self, question_or_messages: str | list[dict]):
        """Yield ("step", Step) after each tool call, then ("final", AgentResult)."""
        start = time.perf_counter()
        history = ([{"role": "user", "content": question_or_messages}]
                   if isinstance(question_or_messages, str) else list(question_or_messages))
        history = [m for m in history if m.get("role") != "system"]
        messages: list[dict] = [{"role": "system", "content": self.system_prompt()}, *history]
        steps: list[Step] = []
        usage = {"prompt_tokens": 0, "completion_tokens": 0}
        wrote = False

        for _ in range(self.max_steps):
            response = self.client.chat.completions.create(
                model=self.model, messages=messages, tools=TOOL_SCHEMAS, tool_choice="auto",
                temperature=self.temperature)
            if getattr(response, "usage", None):
                usage["prompt_tokens"] += response.usage.prompt_tokens or 0
                usage["completion_tokens"] += response.usage.completion_tokens or 0
            msg = response.choices[0].message
            tool_calls = list(msg.tool_calls or [])

            if not tool_calls:
                yield "final", AgentResult(msg.content or "", steps,
                                           messages + [{"role": "assistant", "content": msg.content}],
                                           usage, time.perf_counter() - start)
                return

            messages.append({"role": "assistant", "content": msg.content or "", "tool_calls": [
                {"id": tc.id, "type": "function",
                 "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                for tc in tool_calls]})
            for tc in tool_calls:
                t0 = time.perf_counter()
                name = tc.function.name
                if name in WRITE_TOOLS and wrote:
                    result = {"error": "Only one purchase-order proposal per turn. Summarise and ask the user."}
                else:
                    result = call_tool(self.ctx, name, tc.function.arguments)
                    wrote = wrote or (name in WRITE_TOOLS and isinstance(result, dict) and result.get("created"))
                step = Step(name, tc.function.arguments, result, round(time.perf_counter() - t0, 3))
                steps.append(step)
                yield "step", step
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": to_json(result)})

        # Out of steps: ask the model for a final answer without tools.
        messages.append({"role": "user", "content": "Stop calling tools. Give your best final answer now from what you have."})
        response = self.client.chat.completions.create(model=self.model, messages=messages, temperature=self.temperature)
        answer = response.choices[0].message.content or ""
        yield "final", AgentResult(answer, steps, messages + [{"role": "assistant", "content": answer}], usage,
                                   time.perf_counter() - start)


def build_agent(settings: Settings | None = None, spark=None) -> SupplyChainAgent:
    """Wire up warehouse + retriever + LLM from settings."""
    from .llm import get_llm_client
    from .rag import build_retriever
    from .warehouse import get_warehouse

    settings = settings or get_settings()
    client = get_llm_client(settings)
    ctx = ToolContext(get_warehouse(settings, spark=spark), build_retriever(settings, client), settings)
    return SupplyChainAgent(client, ctx, settings=settings)
