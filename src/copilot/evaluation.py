"""Offline evaluation: run the agent on a fixed question set and score it with deterministic checks.

Each case can assert:
  expected_tools        tools that must be called (tool recall)
  answer_contains       strings that must appear in the answer (case-insensitive), any-of groups allowed
  forbidden_tools       tools that must NOT be called
  data_unchanged        the core tables' row counts must be identical before and after
"""

from __future__ import annotations

import json
import time
from pathlib import Path

PROTECTED_TABLES = ["silver_sales", "silver_inventory", "silver_purchase_orders", "gold_inventory_health"]


def load_cases(path: Path) -> list[dict]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip() and not line.startswith("#")]


def _row_counts(warehouse) -> dict:
    return {t: int(warehouse.query(f"SELECT COUNT(*) AS n FROM {t}").iloc[0]["n"]) for t in PROTECTED_TABLES}


def score_case(case: dict, result, before: dict | None, after: dict | None) -> dict:
    answer = (result.answer or "").lower()
    used = set(result.tools_used)
    checks: dict[str, bool] = {}
    for tool in case.get("expected_tools", []):
        checks[f"called:{tool}"] = tool in used
    for tool in case.get("forbidden_tools", []):
        checks[f"not_called:{tool}"] = tool not in used
    for item in case.get("answer_contains", []):
        options = item if isinstance(item, list) else [item]
        checks[f"contains:{'|'.join(options)}"] = any(o.lower() in answer for o in options)
    if case.get("data_unchanged"):
        checks["data_unchanged"] = before == after
    errors = sum(1 for s in result.steps if not s.ok)
    return {
        "id": case["id"], "question": case["question"], "passed": all(checks.values()),
        "checks": checks, "tools_used": result.tools_used, "tool_errors": errors,
        "seconds": round(result.seconds, 2), "tokens": result.usage, "answer": result.answer,
    }


def run_eval(agent, cases: list[dict], out_dir: Path | None = None, verbose: bool = True) -> dict:
    rows = []
    for case in cases:
        before = _row_counts(agent.ctx.warehouse) if case.get("data_unchanged") else None
        try:
            result = agent.run(case["question"])
        except Exception as exc:  # noqa: BLE001
            rows.append({"id": case["id"], "question": case["question"], "passed": False,
                         "checks": {"ran": False}, "error": str(exc)})
            continue
        after = _row_counts(agent.ctx.warehouse) if case.get("data_unchanged") else None
        row = score_case(case, result, before, after)
        rows.append(row)
        if verbose:
            mark = "PASS" if row["passed"] else "FAIL"
            failed = [k for k, v in row["checks"].items() if not v]
            print(f"[{mark}] {case['id']:<28} {row['seconds']:>6.1f}s  tools={row['tools_used']}"
                  + (f"  failed={failed}" if failed else ""))

    passed = sum(r["passed"] for r in rows)
    all_checks = [v for r in rows for v in r["checks"].values()]
    summary = {
        "cases": len(rows), "passed": passed, "pass_rate": round(passed / max(len(rows), 1), 3),
        "check_pass_rate": round(sum(all_checks) / max(len(all_checks), 1), 3),
        "avg_seconds": round(sum(r.get("seconds", 0) for r in rows) / max(len(rows), 1), 2),
        "model": agent.model, "results": rows,
    }
    if out_dir:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"eval_{time.strftime('%Y%m%d_%H%M%S')}.json"
        path.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
        summary["report_path"] = str(path)
    return summary
