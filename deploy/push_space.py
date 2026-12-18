"""Deploy the public demo to a Hugging Face Space (Docker SDK).

Run by .github/workflows/deploy-space.yml after CI passes on main, or by hand:

    HF_TOKEN=... HF_SPACE=<hf-user>/supply-chain-copilot python deploy/push_space.py

Environment
  HF_TOKEN          Hugging Face token with write access to the Space
  HF_SPACE          <owner>/<space name>; created on first run
  DATABRICKS_HOST   optional; stored as a private Space secret (the LLM endpoint)
  DATABRICKS_TOKEN  optional; stored as a private Space secret
Only the files the Dockerfile needs are uploaded; Hugging Face builds the image itself.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from huggingface_hub import HfApi

ROOT = Path(__file__).resolve().parents[1]
INCLUDE = ["Dockerfile", ".dockerignore", "pyproject.toml", "src", "data/docs", "web"]
SKIP = shutil.ignore_patterns("node_modules", ".next", "out", "__pycache__", "*.egg-info", ".env*", "*.duckdb*")
SPACE_HEADER = """---
title: Supply Chain Copilot
emoji: 📦
colorFrom: indigo
colorTo: blue
sdk: docker
app_port: 7860
pinned: false
short_description: Agentic AI supply-chain planner on a Databricks lakehouse
---

"""


def app_url(space: str) -> str:
    subdomain = space.replace("/", "-").replace("_", "-").replace(".", "-").lower()
    return f"https://{subdomain}.hf.space"


def stage(folder: Path) -> None:
    for item in INCLUDE:
        src, dst = ROOT / item, folder / item
        if src.is_dir():
            shutil.copytree(src, dst, ignore=SKIP)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    (folder / "README.md").write_text(SPACE_HEADER + readme, encoding="utf-8")


def wait_until_running(api: HfApi, space: str, timeout_s: int = 1200) -> str:
    deadline, stage_seen = time.time() + timeout_s, ""
    time.sleep(20)  # let the new commit register before reading the runtime
    while time.time() < deadline:
        stage_now = api.get_space_runtime(space).stage
        if stage_now != stage_seen:
            print(f"  space stage: {stage_now}", flush=True)
            stage_seen = stage_now
        if stage_now == "RUNNING":
            return stage_now
        if stage_now in {"BUILD_ERROR", "RUNTIME_ERROR", "CONFIG_ERROR", "NO_APP_FILE"}:
            raise SystemExit(f"Space failed: {stage_now}. See the build logs at https://huggingface.co/spaces/{space}")
        time.sleep(15)
    raise SystemExit("Timed out waiting for the Space to start.")


def main() -> None:
    token, space = os.getenv("HF_TOKEN"), os.getenv("HF_SPACE")
    if not token or not space or "/" not in space:
        sys.exit("Set HF_TOKEN and HF_SPACE=<owner>/<space name>.")
    api = HfApi(token=token)
    api.create_repo(space, repo_type="space", space_sdk="docker", exist_ok=True)
    for name in ("DATABRICKS_HOST", "DATABRICKS_TOKEN"):
        if os.getenv(name):
            api.add_space_secret(space, name, os.environ[name])
            print(f"  secret {name} set")

    with tempfile.TemporaryDirectory() as tmp:
        stage(Path(tmp))
        sha = os.getenv("GITHUB_SHA", "local")[:7]
        api.upload_folder(repo_id=space, repo_type="space", folder_path=tmp,
                          commit_message=f"Deploy {sha}", delete_patterns=["src/**", "web/**", "data/**"])
    print(f"Uploaded. Building: https://huggingface.co/spaces/{space}", flush=True)
    wait_until_running(api, space)
    print(f"Live: {app_url(space)}")


if __name__ == "__main__":
    main()
