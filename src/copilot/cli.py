"""Command line: `copilot setup | ask | chat | eval | backtest | serve | status`."""

from __future__ import annotations

import argparse
import json
import sys

from .config import PROJECT_ROOT, get_settings


def cmd_setup(args) -> None:
    import duckdb

    from .data_generator import generate, write_bronze
    from .pipeline import build_lakehouse_duckdb

    settings = get_settings()
    print(f"1/3 Generating synthetic data (seed={args.seed}) -> {settings.raw_dir}")
    write_bronze(generate(seed=args.seed), settings.raw_dir, settings.docs_dir)

    print(f"2/3 Building bronze -> silver -> gold lakehouse -> {settings.duckdb_path}")
    settings.duckdb_path.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", ".wal"):
        path = settings.duckdb_path.with_name(settings.duckdb_path.name + suffix)
        if path.exists():
            path.unlink()
    con = duckdb.connect(str(settings.duckdb_path))
    counts = build_lakehouse_duckdb(con, settings.raw_dir)
    risk = con.execute("SELECT stockout_risk, COUNT(*) FROM gold_inventory_health GROUP BY 1 ORDER BY 1").fetchall()
    con.close()
    for table, n in counts.items():
        print(f"     {table:<28} {n:>8,} rows")
    print("     stockout risk mix: " + ", ".join(f"{r}={n}" for r, n in risk))

    print("3/3 Indexing documents for search")
    from .rag import BM25Retriever, load_chunks

    chunks = load_chunks(settings.docs_dir)
    print(f"     {len(chunks)} chunks from {len({c.doc for c in chunks})} documents "
          "(embeddings are built on first use if EMBEDDING_MODEL is set)")
    BM25Retriever(chunks)
    print("Done. Next: `copilot ask \"Which items are at high stockout risk?\"` or `copilot serve` + `npm run dev` in web/")


def _print_steps(step) -> None:
    status = "ok" if step.ok else f"ERROR {step.result.get('error')}"
    print(f"  -> {step.tool}({step.arguments}) [{step.seconds}s] {status}")


def cmd_ask(args) -> None:
    from .agent import build_agent

    agent = build_agent()
    result = agent.run(" ".join(args.question), on_step=_print_steps if args.verbose else None)
    print("\n" + result.answer)
    print(f"\n[{len(result.steps)} tool calls, {result.seconds:.1f}s, tokens {result.usage}]")


def cmd_chat(args) -> None:
    from .agent import build_agent

    agent = build_agent()
    history: list[dict] = []
    print("Supply Chain Copilot. Type 'exit' to quit.")
    while True:
        try:
            question = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if question.lower() in {"exit", "quit"}:
            break
        if not question:
            continue
        history.append({"role": "user", "content": question})
        result = agent.run(history, on_step=_print_steps)
        history.append({"role": "assistant", "content": result.answer})
        print(f"\ncopilot> {result.answer}")


def cmd_eval(args) -> None:
    from .agent import build_agent
    from .evaluation import load_cases, run_eval

    agent = build_agent()
    cases = load_cases(PROJECT_ROOT / "evals" / "eval_set.jsonl")
    if args.only:
        cases = [c for c in cases if c["id"] in args.only]
    summary = run_eval(agent, cases, out_dir=PROJECT_ROOT / "evals" / "results")
    print(f"\nPassed {summary['passed']}/{summary['cases']} cases "
          f"(check pass rate {summary['check_pass_rate']:.0%}, avg {summary['avg_seconds']}s) -> {summary.get('report_path')}")
    sys.exit(0 if summary["passed"] == summary["cases"] else 1)


def cmd_backtest(args) -> None:
    from .backtest import format_report, run_backtest
    from .warehouse import get_warehouse

    wh = get_warehouse(get_settings())
    try:
        sales = wh.query("SELECT sale_date, store_id, sku, units_sold FROM silver_sales")
    finally:
        getattr(wh, "close", lambda: None)()
    result = run_backtest(sales, horizon=args.horizon, origins=args.origins)
    print(format_report(result))
    out = PROJECT_ROOT / "evals" / "results" / "backtest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"\nSaved -> {out}")


def cmd_serve(args) -> None:
    import uvicorn

    print(f"API on http://localhost:{args.port}  (docs: /docs). Start the dashboard with `npm run dev` in web/.")
    uvicorn.run("copilot.api:app", host=args.host, port=args.port, reload=args.reload)


def cmd_status(args) -> None:
    s = get_settings()
    print(json.dumps({
        "backend": s.backend, "duckdb_path": str(s.duckdb_path), "lakehouse_built": s.duckdb_path.exists(),
        "llm_provider": s.llm_provider, "llm_model": s.llm_model, "llm_key_set": bool(s.llm_api_key),
        "llm_base_url": s.llm_base_url or None, "embedding_model": s.embedding_model or "(BM25 keyword search)",
        "vector_search_index": s.vector_search_index or None,
    }, indent=2))


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="copilot", description="Agentic supply-chain copilot")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("setup", help="generate data and build the local lakehouse")
    p.add_argument("--seed", type=int, default=42)
    p.set_defaults(func=cmd_setup)
    p = sub.add_parser("ask", help="ask one question")
    p.add_argument("question", nargs="+")
    p.add_argument("-q", "--quiet", dest="verbose", action="store_false", help="hide tool calls")
    p.set_defaults(func=cmd_ask)
    sub.add_parser("chat", help="interactive chat").set_defaults(func=cmd_chat)
    p = sub.add_parser("eval", help="run the evaluation set")
    p.add_argument("--only", nargs="*", help="case ids to run")
    p.set_defaults(func=cmd_eval)
    p = sub.add_parser("backtest", help="score the demand forecast against baselines on past data")
    p.add_argument("--horizon", type=int, default=14)
    p.add_argument("--origins", type=int, default=4)
    p.set_defaults(func=cmd_backtest)
    p = sub.add_parser("serve", help="run the API for the Next.js dashboard")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--reload", action="store_true")
    p.set_defaults(func=cmd_serve)
    sub.add_parser("status", help="show configuration").set_defaults(func=cmd_status)
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
