import duckdb
import pytest

from copilot.config import get_settings
from copilot.data_generator import generate, write_bronze
from copilot.pipeline import build_lakehouse_duckdb
from copilot.rag import BM25Retriever, load_chunks
from copilot.tools import ToolContext
from copilot.warehouse import DuckDBWarehouse


@pytest.fixture(scope="session")
def lakehouse(tmp_path_factory):
    root = tmp_path_factory.mktemp("lake")
    settings = get_settings(raw_dir=root / "raw", docs_dir=root / "docs", duckdb_path=root / "lake.duckdb",
                            embedding_model="", backend="duckdb")
    # copy the hand-written policy doc next to the generated contracts
    from copilot.config import PROJECT_ROOT

    (root / "docs").mkdir()
    policy = PROJECT_ROOT / "data" / "docs" / "inventory_replenishment_policy.md"
    (root / "docs" / policy.name).write_text(policy.read_text(encoding="utf-8"), encoding="utf-8")
    write_bronze(generate(seed=42), settings.raw_dir, settings.docs_dir)
    con = duckdb.connect(str(settings.duckdb_path))
    build_lakehouse_duckdb(con, settings.raw_dir)
    con.close()
    return settings


@pytest.fixture()
def ctx(lakehouse):
    wh = DuckDBWarehouse(lakehouse.duckdb_path)
    wh.execute("DELETE FROM proposed_purchase_orders")
    yield ToolContext(wh, BM25Retriever(load_chunks(lakehouse.docs_dir)), lakehouse)
    wh.close()
