"""Run a notebook from the Databricks Git folder on serverless compute, from your laptop.

    python databricks/run_notebook.py 01_bronze_ingest [--param key=value ...] [--pull]

Uses DATABRICKS_HOST / DATABRICKS_AUTH_TYPE from .env (browser login, cached after the first time).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import copilot.config  # noqa: E402,F401  (loads .env and the OS certificate store)
from databricks.sdk import WorkspaceClient  # noqa: E402
from databricks.sdk.service import jobs  # noqa: E402

REPO_NAME = "supply-chain-copilot"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("notebook", help="e.g. 01_bronze_ingest")
    parser.add_argument("--param", action="append", default=[], help="widget value, key=value")
    parser.add_argument("--pull", action="store_true", help="update the Git folder to the latest main first")
    args = parser.parse_args()

    w = WorkspaceClient()
    repo_path = f"/Workspace/Users/{w.current_user.me().user_name}/{REPO_NAME}"
    if args.pull:
        # Git folders under /Users are not always returned by repos.list(); their object id is the repo id.
        repo_id = w.workspace.get_status(repo_path).object_id
        w.repos.update(repo_id, branch="main")
        print(f"Git folder at {(w.repos.get(repo_id).head_commit_id or '')[:7]}")

    params = dict(p.split("=", 1) for p in args.param)
    notebook_path = f"{repo_path}/databricks/notebooks/{args.notebook}"
    run = w.jobs.submit(
        run_name=f"copilot {args.notebook}",
        tasks=[jobs.SubmitTask(task_key="main", notebook_task=jobs.NotebookTask(
            notebook_path=notebook_path, base_parameters=params, source=jobs.Source.WORKSPACE))],
    )
    run_id = run.response.run_id
    info = w.jobs.get_run(run_id)
    print(f"Running {args.notebook} ... {info.run_page_url}")
    start = time.time()
    while True:
        info = w.jobs.get_run(run_id)
        state = info.state.life_cycle_state
        if state in (jobs.RunLifeCycleState.TERMINATED, jobs.RunLifeCycleState.SKIPPED,
                     jobs.RunLifeCycleState.INTERNAL_ERROR):
            break
        time.sleep(10)
    result = info.state.result_state
    print(f"{args.notebook}: {result.value if result else state.value} in {time.time() - start:.0f}s")
    if result != jobs.RunResultState.SUCCESS:
        task_run = info.tasks[0].run_id
        out = w.jobs.get_run_output(task_run)
        print("ERROR:", out.error or info.state.state_message)
        if out.error_trace:
            print(out.error_trace[-3000:])
        return 1
    out = w.jobs.get_run_output(info.tasks[0].run_id)
    if out.notebook_output and out.notebook_output.result:
        print("RESULT:", out.notebook_output.result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
