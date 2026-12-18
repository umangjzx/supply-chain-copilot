import pytest

from copilot.guardrails import UnsafeSQLError, validate_select


@pytest.mark.parametrize("sql", [
    "SELECT * FROM gold_inventory_health",
    "with x as (select 1 as a) select a from x",
    "SELECT sku FROM silver_products WHERE product_name = 'Delete me; drop'",  # keywords inside strings are fine
    "SELECT REPLACE(sku, '-', '') FROM silver_products;",
])
def test_allows_reads(sql):
    wrapped = validate_select(sql, max_rows=50)
    assert wrapped.startswith("SELECT * FROM (") and wrapped.endswith("LIMIT 51")


@pytest.mark.parametrize("sql", [
    "DROP TABLE silver_sales",
    "DELETE FROM silver_sales",
    "SELECT 1; DROP TABLE silver_sales",
    "UPDATE silver_inventory SET on_hand_units = 0",
    "WITH x AS (SELECT 1) INSERT INTO t SELECT * FROM x",
    "SELECT * FROM read_csv_auto('C:/secrets.csv')",
    "SELECT * FROM 'data/raw/sales.csv'",
    "SELECT getenv('LLM_API_KEY')",
    "/* hi */ ATTACH 'x.db'",
    "",
])
def test_blocks_unsafe(sql):
    with pytest.raises(UnsafeSQLError):
        validate_select(sql)
