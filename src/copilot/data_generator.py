"""Synthetic but realistic retail supply-chain data (the "bronze" source files).

Generates 8 stores x 40 SKUs x 182 days of sales with weekly seasonality, trends,
promotions and a few demand surges, plus inventory, purchase-order history with
supplier delays, and one contract document per supplier. Deterministic for a seed.

A little dirt is injected on purpose (duplicate rows, negative units, messy IDs) so
the silver layer has real cleaning to do.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

END_DATE = date(2026, 12, 15)
HISTORY_DAYS = 182

SUPPLIERS = [
    # id, name, country, lead_time, moq, on_time_prob, payment_terms
    ("SUP01", "FreshFields Farms", "India", 3, 50, 0.93, "Net 15"),
    ("SUP02", "BlueRiver Beverages", "India", 7, 200, 0.90, "Net 30"),
    ("SUP03", "Sunrise Dairy Co-op", "India", 2, 100, 0.96, "Net 7"),
    ("SUP04", "GreenLeaf Snacks", "India", 10, 300, 0.68, "Net 45"),
    ("SUP05", "HomeCare Essentials", "India", 14, 500, 0.88, "Net 60"),
]

CATEGORY_SUPPLIER = {
    "Fresh Produce": ("SUP01", 7),
    "Beverages": ("SUP02", 180),
    "Dairy": ("SUP03", 10),
    "Snacks": ("SUP04", 120),
    "Home Care": ("SUP05", 720),
}

# name, unit_cost, unit_price, base daily demand at an average store
PRODUCTS = {
    "Fresh Produce": [
        ("Bananas (1 dozen)", 40, 60, 30), ("Tomatoes 1kg", 25, 40, 25),
        ("Onions 1kg", 28, 45, 28), ("Potatoes 1kg", 22, 35, 26),
        ("Apples 1kg", 110, 160, 12), ("Spinach Bunch", 15, 25, 15),
        ("Mangoes 1kg", 90, 140, 10), ("Lemons Pack of 6", 20, 35, 14),
    ],
    "Beverages": [
        ("Mineral Water 1L", 12, 20, 40), ("Cola 750ml", 30, 45, 20),
        ("Orange Juice 1L", 75, 110, 8), ("Iced Tea 500ml", 25, 40, 10),
        ("Energy Drink 250ml", 70, 110, 9), ("Coconut Water 200ml", 30, 45, 12),
        ("Cold Coffee 200ml", 35, 55, 9), ("Masala Soda 300ml", 15, 25, 14),
    ],
    "Dairy": [
        ("Toned Milk 1L", 50, 62, 45), ("Curd 400g", 35, 50, 22),
        ("Paneer 200g", 70, 95, 14), ("Butter 100g", 48, 60, 15),
        ("Cheese Slices 200g", 95, 135, 8), ("Greek Yogurt 100g", 30, 45, 9),
        ("Ghee 500ml", 260, 330, 5), ("Sweet Lassi 200ml", 18, 28, 16),
    ],
    "Snacks": [
        ("Potato Chips 50g", 14, 20, 30), ("Nachos 150g", 60, 90, 9),
        ("Roasted Peanuts 200g", 40, 60, 11), ("Chocolate Bar 50g", 30, 45, 22),
        ("Cookies 200g", 32, 50, 18), ("Protein Bar 60g", 70, 110, 7),
        ("Namkeen Mix 400g", 70, 105, 12), ("Butter Popcorn 90g", 25, 40, 10),
    ],
    "Home Care": [
        ("Dish Soap 500ml", 70, 99, 8), ("Detergent Powder 1kg", 120, 170, 9),
        ("Floor Cleaner 1L", 95, 140, 6), ("Toilet Cleaner 500ml", 75, 105, 6),
        ("Hand Wash 200ml", 55, 85, 8), ("Garbage Bags 30pc", 60, 95, 5),
        ("Paper Towels 2 Rolls", 70, 110, 6), ("Air Freshener 240ml", 110, 160, 4),
    ],
}

STORES = [
    # id, name, city, region, format, size factor
    ("ST01", "Mumbai West", "Mumbai", "West", "Hypermarket", 1.6),
    ("ST02", "Delhi Central", "New Delhi", "North", "Supermarket", 1.3),
    ("ST03", "Bengaluru Indiranagar", "Bengaluru", "South", "Supermarket", 1.2),
    ("ST04", "Chennai T Nagar", "Chennai", "South", "Supermarket", 1.0),
    ("ST05", "Hyderabad Hitech City", "Hyderabad", "South", "Express", 0.8),
    ("ST06", "Pune Koregaon Park", "Pune", "West", "Express", 0.7),
    ("ST07", "Kolkata Salt Lake", "Kolkata", "East", "Supermarket", 1.0),
    ("ST08", "Ahmedabad SG Highway", "Ahmedabad", "West", "Express", 0.75),
]

# Demand surges in the last 14 days (the "story" in the data): (sku, store, multiplier)
SURGES = [("SKU-028", "ST01", 3.0), ("SKU-028", "ST03", 2.8), ("SKU-017", "ST05", 1.8), ("SKU-014", "ST02", 2.5)]
# Slow movers that are heavily overstocked: (sku, store)
OVERSTOCK = [("SKU-040", "ST04"), ("SKU-038", "ST07"), ("SKU-023", "ST06")]

DOW_FACTOR = np.array([0.92, 0.90, 0.93, 0.97, 1.08, 1.25, 1.20])  # Mon..Sun


@dataclass
class GeneratedData:
    products: pd.DataFrame
    stores: pd.DataFrame
    suppliers: pd.DataFrame
    sales: pd.DataFrame
    inventory: pd.DataFrame
    purchase_orders: pd.DataFrame

    def tables(self) -> dict[str, pd.DataFrame]:
        return {
            "products": self.products,
            "stores": self.stores,
            "suppliers": self.suppliers,
            "sales": self.sales,
            "inventory": self.inventory,
            "purchase_orders": self.purchase_orders,
        }


def _products() -> pd.DataFrame:
    rows, n = [], 1
    for category, items in PRODUCTS.items():
        supplier_id, shelf_life = CATEGORY_SUPPLIER[category]
        for name, cost, price, demand in items:
            rows.append({
                "sku": f"SKU-{n:03d}", "product_name": name, "category": category,
                "supplier_id": supplier_id, "unit_cost": float(cost), "unit_price": float(price),
                "shelf_life_days": shelf_life, "_base_demand": demand,
            })
            n += 1
    return pd.DataFrame(rows)


def generate(seed: int = 42, end_date: date = END_DATE, days: int = HISTORY_DAYS) -> GeneratedData:
    rng = np.random.default_rng(seed)
    products = _products()
    stores = pd.DataFrame(STORES, columns=["store_id", "store_name", "city", "region", "store_format", "_size"])
    suppliers = pd.DataFrame(
        [(s[0], s[1], s[2], s[3], s[4], s[6], f"{s[0].lower()}_contract.md") for s in SUPPLIERS],
        columns=["supplier_id", "supplier_name", "country", "lead_time_days", "min_order_qty",
                 "payment_terms", "contract_doc"],
    )
    on_time = {s[0]: s[5] for s in SUPPLIERS}

    dates = pd.date_range(end=pd.Timestamp(end_date), periods=days, freq="D")
    dow = DOW_FACTOR[dates.day_of_week.to_numpy()]
    t = np.arange(days) / days

    # --- daily sales for every store x sku ---------------------------------------
    items = products.merge(stores, how="cross")
    n_items = len(items)
    base = (items["_base_demand"] * items["_size"]).to_numpy()[:, None]
    trend = 1 + rng.uniform(-0.10, 0.15, size=(n_items, 1)) * t[None, :]
    promo = rng.random((n_items, days)) < 0.04
    promo_lift = np.where(promo, 1.6, 1.0)
    surge = np.ones((n_items, days))
    for sku, store, mult in SURGES:
        idx = items.index[(items["sku"] == sku) & (items["store_id"] == store)][0]
        surge[idx, -14:] = np.linspace(1.3, mult, 14)
    lam = base * dow[None, :] * trend * promo_lift * surge
    units = rng.poisson(lam)

    price = items["unit_price"].to_numpy()[:, None]
    discount = np.where(promo, 0.10, 0.0)
    sales = pd.DataFrame({
        "sale_date": np.tile(dates.date, n_items),
        "store_id": np.repeat(items["store_id"].to_numpy(), days),
        "sku": np.repeat(items["sku"].to_numpy(), days),
        "units_sold": units.ravel(),
        "unit_price": np.repeat(price.ravel(), days),
        "discount_pct": discount.ravel(),
        "on_promo": promo.ravel(),
    })
    sales["revenue"] = (sales["units_sold"] * sales["unit_price"] * (1 - sales["discount_pct"])).round(2)

    # --- inventory snapshot -------------------------------------------------------
    recent_demand = units[:, -28:].mean(axis=1)
    last7 = units[:, -7:].mean(axis=1)
    cover = rng.uniform(8, 30, size=n_items)
    on_hand = np.round(recent_demand * cover)
    item_keys = list(zip(items["sku"], items["store_id"]))
    surge_keys = {(s, st) for s, st, _ in SURGES}
    for i, key in enumerate(item_keys):
        if key in surge_keys:
            on_hand[i] = round(last7[i] * rng.uniform(1.0, 2.5))
        elif key in OVERSTOCK:
            on_hand[i] = round(recent_demand[i] * rng.uniform(70, 95))
    inventory = pd.DataFrame({
        "snapshot_date": end_date, "store_id": items["store_id"], "sku": items["sku"],
        "on_hand_units": on_hand.astype(int),
    })

    # --- purchase-order history ---------------------------------------------------
    sup = suppliers.set_index("supplier_id")
    po_rows = []
    start = dates[0].date()
    for i, row in items.iterrows():
        lead = int(sup.at[row["supplier_id"], "lead_time_days"])
        moq = int(sup.at[row["supplier_id"], "min_order_qty"])
        cycle = lead + 7
        qty = max(moq, int(np.ceil(cycle * recent_demand[i] / 10) * 10))
        order_day = start + timedelta(days=int(rng.integers(0, cycle)))
        while order_day <= end_date:
            expected = order_day + timedelta(days=lead)
            late = rng.random() > on_time[row["supplier_id"]]
            delay = int(rng.integers(1, 8 if row["supplier_id"] == "SUP04" else 4)) if late else 0
            received = expected + timedelta(days=delay)
            is_open = received > end_date
            if is_open and (row["sku"], row["store_id"]) in surge_keys:
                break  # nothing on order for the surging items: that is the risk story
            po_rows.append({
                "supplier_id": row["supplier_id"], "store_id": row["store_id"], "sku": row["sku"],
                "quantity": qty, "unit_cost": row["unit_cost"], "order_date": order_day,
                "expected_date": expected,
                "received_date": None if is_open else received,
                "delay_days": None if is_open else delay,
                "status": "OPEN" if is_open else "RECEIVED",
            })
            order_day += timedelta(days=cycle)
    purchase_orders = pd.DataFrame(po_rows).sort_values("order_date").reset_index(drop=True)
    purchase_orders.insert(0, "po_id", [f"PO-{i + 1:06d}" for i in range(len(purchase_orders))])

    # --- inject dirt that the silver layer must clean ------------------------------
    dirty = sales.sample(n=40, random_state=seed)
    bad_units = sales.sample(n=12, random_state=seed + 1).assign(units_sold=lambda d: -d["units_sold"] - 1)
    sales = pd.concat([sales, dirty, bad_units], ignore_index=True)
    messy = sales.sample(frac=0.002, random_state=seed + 2).index
    sales.loc[messy, "store_id"] = " " + sales.loc[messy, "store_id"].str.lower() + " "

    products = products.drop(columns=["_base_demand"])
    stores = stores.drop(columns=["_size"])
    return GeneratedData(products, stores, suppliers, sales, inventory, purchase_orders)


def contract_markdown(supplier: pd.Series) -> str:
    sid = supplier["supplier_id"]
    terms = {
        "SUP01": dict(otd=95, penalty=1.0, cap=5, expedite="2 days for a 10% surcharge", quality="Produce must arrive at 2-8 °C where required and with at least 80% of shelf life remaining. Damaged or spoiled produce is credited in full if reported within 24 hours of delivery."),
        "SUP02": dict(otd=92, penalty=1.5, cap=7.5, expedite="3 days for a 12% surcharge", quality="Beverages must have at least 6 months of shelf life remaining on delivery. Leaking or dented units are replaced free of charge in the next delivery."),
        "SUP03": dict(otd=97, penalty=2.0, cap=10, expedite="same-day for an 8% surcharge (orders before 10:00)", quality="Cold chain at 2-4 °C must be maintained end to end; temperature logs are shared with every delivery. Any break in cold chain allows rejection of the full consignment."),
        "SUP04": dict(otd=90, penalty=2.0, cap=10, expedite="5 days for a 15% surcharge, subject to factory capacity", quality="Snacks must have at least 75% of shelf life remaining. Crushed packs above 2% of a consignment may be returned at the supplier's cost."),
        "SUP05": dict(otd=90, penalty=1.0, cap=5, expedite="7 days for a 10% surcharge", quality="Products must comply with applicable labelling and safety-data-sheet requirements. Leaking containers are credited in full."),
    }[sid]
    return f"""# Supply Agreement: {supplier['supplier_name']} ({sid})

Buyer: Copilot Retail Pvt Ltd (fictional). Supplier: {supplier['supplier_name']} (fictional), {supplier['country']}.
Term: 1 January 2026 to 31 December 2027, renewing yearly unless either party gives 60 days' notice.

## 1. Ordering and minimum order quantity
Purchase orders are placed per store and per SKU through the buyer's procurement system.
The minimum order quantity (MOQ) is {supplier['min_order_qty']} units per SKU per purchase order.
Orders below the MOQ may be rejected or charged a small-order fee of INR 1,500.

## 2. Lead time and delivery
Standard lead time is {supplier['lead_time_days']} calendar days from purchase-order acceptance to delivery at the store.
The supplier commits to an on-time delivery rate of at least {terms['otd']}% measured monthly.
Expedited delivery is available in {terms['expedite']}.

## 3. Late delivery penalties
For each full day a delivery is late beyond the agreed date, the buyer may deduct {terms['penalty']}% of the
purchase-order value, capped at {terms['cap']}% of that purchase order. Repeated failure to meet the on-time
commitment for two consecutive months allows the buyer to source the affected SKUs from an alternate supplier
without breaching this agreement.

## 4. Pricing and payment
Unit prices are fixed for each calendar quarter and listed in Annex A. Price changes require 30 days' written notice.
Payment terms are {supplier['payment_terms']} from the date of a correct invoice.

## 5. Quality and returns
{terms['quality']}

## 6. Force majeure
Neither party is liable for delays caused by events beyond reasonable control (natural disasters, strikes,
government action). The affected party must notify the other within 48 hours and propose a recovery plan.

## 7. Escalation
Operational issues go first to the supplier's account manager, then to the supplier's head of sales if
unresolved within 2 business days. Disputes not resolved within 30 days go to arbitration in Mumbai.
"""


def write_bronze(data: GeneratedData, raw_dir: Path, docs_dir: Path | None = None) -> None:
    raw_dir = Path(raw_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)
    for name, df in data.tables().items():
        df.to_csv(raw_dir / f"{name}.csv", index=False)
    if docs_dir is not None:
        docs_dir = Path(docs_dir)
        docs_dir.mkdir(parents=True, exist_ok=True)
        for _, supplier in data.suppliers.iterrows():
            (docs_dir / supplier["contract_doc"]).write_text(contract_markdown(supplier), encoding="utf-8")
