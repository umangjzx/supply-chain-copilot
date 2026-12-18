import json
from types import SimpleNamespace as NS

from copilot.agent import SupplyChainAgent
from copilot.tools import call_tool, review_proposal


def test_pipeline_cleaned_bronze(ctx):
    wh = ctx.warehouse
    bronze = int(wh.query("SELECT COUNT(*) AS n FROM bronze_sales").iloc[0]["n"])
    silver = int(wh.query("SELECT COUNT(*) AS n FROM silver_sales").iloc[0]["n"])
    assert bronze - silver == 52  # 40 duplicates + 12 negative rows removed
    assert int(wh.query("SELECT COUNT(*) AS n FROM silver_sales WHERE store_id <> UPPER(TRIM(store_id))").iloc[0]["n"]) == 0


def test_surging_items_are_high_risk(ctx):
    df = ctx.warehouse.query("SELECT sku, store_id FROM gold_inventory_health WHERE stockout_risk = 'HIGH'")
    pairs = set(zip(df["sku"], df["store_id"]))
    assert {("SKU-028", "ST01"), ("SKU-028", "ST03"), ("SKU-014", "ST02")} <= pairs


def test_worst_supplier_is_greenleaf(ctx):
    r = call_tool(ctx, "run_sql", {"query": "SELECT supplier_name FROM gold_supplier_scorecard ORDER BY on_time_rate LIMIT 1"})
    assert r["rows"][0]["supplier_name"] == "GreenLeaf Snacks"


def test_run_sql_blocks_writes(ctx):
    assert "error" in call_tool(ctx, "run_sql", {"query": "DROP TABLE silver_sales"})
    assert "error" in call_tool(ctx, "describe_table", {"table": "x; drop"})


def test_forecast_tool(ctx):
    r = call_tool(ctx, "forecast_demand", {"sku": "SKU-028", "store_id": "ST01", "horizon_days": 14})
    assert r["replenishment"]["reorder_needed"]
    assert r["replenishment"]["projected_stockout_day"] <= 5
    assert r["supplier"]["high_risk_supplier"] is True
    assert r["replenishment"]["recommended_qty"] >= 300


def test_search_documents_finds_contract(ctx):
    r = call_tool(ctx, "search_documents", {"query": "GreenLeaf late delivery penalty"})
    assert any(h["doc"] == "sup04_contract.md" for h in r["results"])


def test_draft_po_flow_and_human_approval(ctx):
    bad = call_tool(ctx, "draft_purchase_order", {"sku": "SKU-028", "store_id": "ST01", "quantity": 10,
                                                   "reason": "Too small an order for the MOQ"})
    assert "MOQ" in bad["error"]
    ok = call_tool(ctx, "draft_purchase_order", {"sku": "SKU-028", "store_id": "ST01", "quantity": 2000,
                                                  "reason": "Projected stockout in 2 days; GreenLeaf lead time 10 days"})
    assert ok["created"] and ok["status"] == "PENDING_APPROVAL"
    assert ok["total_cost"] == 60000.0 and ok["approval_required_from"] == "Store Manager"
    dup = call_tool(ctx, "draft_purchase_order", {"sku": "SKU-028", "store_id": "ST01", "quantity": 2000,
                                                   "reason": "Second attempt should be deduplicated"})
    assert dup["created"] is False
    review_proposal(ctx.warehouse, ok["proposal_id"], True, "tester", "ok")
    status = ctx.warehouse.query("SELECT status, decided_by FROM proposed_purchase_orders").iloc[0]
    assert status["status"] == "APPROVED" and status["decided_by"] == "tester"


class FakeLLM:
    """Scripted chat-completions client: first asks for a tool, then answers."""

    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        tool, content = self.script.pop(0)
        calls = None
        if tool:
            calls = [NS(id="call_1", function=NS(name=tool[0], arguments=json.dumps(tool[1])))]
        return NS(choices=[NS(message=NS(content=content, tool_calls=calls))],
                  usage=NS(prompt_tokens=10, completion_tokens=5))


def test_agent_loop_feeds_tool_results_back(ctx):
    llm = FakeLLM([
        (("run_sql", {"query": "SELECT COUNT(*) AS n FROM gold_inventory_health WHERE stockout_risk = 'HIGH'"}), None),
        (None, "There are 11 HIGH-risk items."),
    ])
    agent = SupplyChainAgent(llm, ctx, model="fake")
    result = agent.run("How many items are at high risk?")
    assert result.answer == "There are 11 HIGH-risk items."
    assert result.tools_used == ["run_sql"] and result.steps[0].ok
    tool_msg = llm.calls[1]["messages"][-1]
    assert tool_msg["role"] == "tool" and '"n": 11' in tool_msg["content"]
    assert "2026-12-15" in llm.calls[0]["messages"][0]["content"]  # data date in system prompt


def test_agent_stops_after_max_steps(ctx):
    looping = [(("list_tables", {}), None)] * 3 + [(None, "final")]
    agent = SupplyChainAgent(FakeLLM(looping), ctx, model="fake", max_steps=3)
    result = agent.run("loop forever")
    assert result.answer == "final" and len(result.steps) == 3
