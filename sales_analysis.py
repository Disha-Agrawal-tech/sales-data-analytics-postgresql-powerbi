"""
End-to-end sales analysis: Excel -> PostgreSQL -> pandas EDA -> charts and insights.

Usage:
    python sales_analysis.py            # creates the database/tables if missing, then analyses
    python sales_analysis.py --reload   # reload the tables from Excel, then analyse
                                        # (afterwards re-run sales_analysis.sql to rebuild the view)
"""
import os
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")  # draw charts straight to files, no window needed
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import psycopg2
import seaborn as sns
from dotenv import load_dotenv
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL

ROOT = Path(__file__).resolve().parent
EXCEL = ROOT / "data" / "Regional Sales Dataset.xlsx"
IMAGES = ROOT / "images"

load_dotenv(ROOT / ".env")  # database credentials live in .env, never in the code
DB = {
    "host": os.getenv("PG_HOST", "localhost"),
    "port": int(os.getenv("PG_PORT", "5432")),
    "user": os.getenv("PG_USER", "postgres"),
    "password": os.getenv("PG_PASSWORD"),
    "dbname": os.getenv("PG_DB", "sales_analysis"),
}


# ---------------------------------------------------------------- 1. database
def ensure_database():
    """Create the project database if it does not exist yet."""
    conn = psycopg2.connect(**{**DB, "dbname": "postgres"})
    conn.autocommit = True  # CREATE DATABASE cannot run inside a transaction
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DB["dbname"],))
        if cur.fetchone() is None:
            cur.execute(f'CREATE DATABASE "{DB["dbname"]}"')
            print(f"Created database {DB['dbname']}")
    conn.close()


def get_engine():
    url = URL.create("postgresql+psycopg2", username=DB["user"], password=DB["password"],
                     host=DB["host"], port=DB["port"], database=DB["dbname"])
    return create_engine(url)


# ---------------------------------------------------------------- 2. read, clean, load
def read_and_clean():
    """Read every Excel sheet, report data quality and return four tidy tables."""
    sheets = pd.read_excel(EXCEL, sheet_name=None)

    print("\n=== DATA QUALITY (raw sheets) ===")
    for name, df in sheets.items():
        print(f"{name:<14} rows={len(df):>6}  missing={int(df.isna().sum().sum())}  "
              f"duplicate_rows={int(df.duplicated().sum())}")

    # The State Regions sheet stores its real header in the first data row.
    states = sheets["State Regions"]
    states.columns = states.iloc[0]
    states = states.iloc[1:].rename(columns={"State Code": "state_code", "Region": "region"})

    orders = sheets["Sales Orders"].rename(columns={
        "OrderNumber": "order_number", "OrderDate": "order_date",
        "Customer Name Index": "customer_id", "Channel": "channel",
        "Currency Code": "currency_code", "Warehouse Code": "warehouse_code",
        "Delivery Region Index": "region_id", "Product Description Index": "product_id",
        "Order Quantity": "order_quantity", "Unit Price": "unit_price",
        "Line Total": "line_total", "Total Unit Cost": "unit_cost",  # cost is per unit
    })
    orders = orders.drop_duplicates()
    orders["order_date"] = pd.to_datetime(orders["order_date"]).dt.date
    orders.insert(0, "line_id", np.arange(1, len(orders) + 1))  # surrogate key
    # OrderNumber is reused across dates in this dataset, so one order = number + date.
    orders.insert(1, "order_id", orders.order_number + " | " + orders.order_date.astype(str))

    customers = sheets["Customers"].rename(columns={
        "Customer Index": "customer_id", "Customer Names": "customer_name"})

    products = (sheets["Products"]
                .merge(sheets["2017 Budgets"], on="Product Name", how="left")
                .rename(columns={"Index": "product_id", "Product Name": "product_name",
                                 "2017 Budgets": "budget_2017"}))

    regions = (sheets["Regions"]
               .rename(columns={"id": "region_id", "name": "city"})
               .merge(states[["state_code", "region"]], on="state_code", how="left"))
    unmapped = regions.loc[regions["region"].isna(), "state_code"].unique()
    if len(unmapped):
        print("State codes without a region:", list(unmapped))
        regions["region"] = regions["region"].fillna("Unknown")

    # Sanity check: line_total must equal quantity x price.
    bad = (~np.isclose(orders.order_quantity * orders.unit_price, orders.line_total, atol=0.05)).sum()
    print(f"Rows where line_total != quantity * unit_price: {bad}")

    return {"dim_customer": customers, "dim_product": products,
            "dim_region": regions, "fact_sales": orders}


def load_to_postgres(engine, tables):
    """Write the tables and add primary and foreign keys."""
    with engine.begin() as conn:
        conn.execute(text("DROP VIEW IF EXISTS v_sales"))
        conn.execute(text("DROP TABLE IF EXISTS fact_sales, dim_customer, dim_product, dim_region"))
        for name, df in tables.items():
            df.to_sql(name, conn, index=False, chunksize=5000, method="multi")
        for table, key in [("dim_customer", "customer_id"), ("dim_product", "product_id"),
                           ("dim_region", "region_id"), ("fact_sales", "line_id")]:
            conn.execute(text(f"ALTER TABLE {table} ADD PRIMARY KEY ({key})"))
        for key, dim in [("customer_id", "dim_customer"), ("product_id", "dim_product"),
                         ("region_id", "dim_region")]:
            conn.execute(text(f"ALTER TABLE fact_sales ADD FOREIGN KEY ({key}) REFERENCES {dim} ({key})"))
    print("Loaded:", {name: len(df) for name, df in tables.items()})


def load_from_postgres(engine):
    """Read the star schema back and join it into one analysis table."""
    fact = pd.read_sql("SELECT * FROM fact_sales", engine, parse_dates=["order_date"])
    df = (fact
          .merge(pd.read_sql("SELECT * FROM dim_customer", engine), on="customer_id")
          .merge(pd.read_sql("SELECT * FROM dim_product", engine), on="product_id")
          .merge(pd.read_sql("SELECT region_id, city, state, region FROM dim_region", engine), on="region_id"))
    assert len(df) == len(fact), "a join dropped or duplicated rows"
    # Derived columns
    df["total_cost"] = df.order_quantity * df.unit_cost
    df["profit"] = df.line_total - df.total_cost
    df["year"] = df.order_date.dt.year
    df["month"] = df.order_date.dt.to_period("M").dt.to_timestamp()
    return df


# ---------------------------------------------------------------- 3. analysis
def money(x):
    return f"${x / 1e9:,.2f}B" if abs(x) >= 1e9 else f"${x / 1e6:,.1f}M"


def summarise(df, by):
    """Revenue, profit, orders and margin for any grouping column."""
    out = df.groupby(by).agg(revenue=("line_total", "sum"), profit=("profit", "sum"),
                             quantity=("order_quantity", "sum"), orders=("order_id", "nunique"))
    out["margin_pct"] = 100 * out.profit / out.revenue
    return out.sort_values("revenue", ascending=False)


def save(fig, name):
    fig.tight_layout()
    fig.savefig(IMAGES / name, dpi=150)
    plt.close(fig)


def bar_chart(series, title, name, color="#2563EB"):
    fig, ax = plt.subplots(figsize=(9, 5))
    sns.barplot(x=series.values / 1e6, y=series.index.astype(str), ax=ax, color=color)
    ax.set(title=title, xlabel="Revenue (USD millions)", ylabel="")
    save(fig, name)


def analyse(df):
    IMAGES.mkdir(exist_ok=True)
    sns.set_theme(style="whitegrid")

    print("\n=== EXPLORATORY ANALYSIS ===")
    print("Shape:", df.shape, "| Dates:", df.order_date.min().date(), "to", df.order_date.max().date())
    print(df[["order_quantity", "unit_price", "line_total", "unit_cost", "profit"]].describe().round(2))

    revenue, profit = df.line_total.sum(), df.profit.sum()
    orders = df.order_id.nunique()
    print("\n=== HEADLINE KPIs ===")
    print(f"Total revenue       {money(revenue)}")
    print(f"Total gross profit  {money(profit)}  (margin {100 * profit / revenue:.1f}%)")
    print(f"Total orders        {orders:,}")
    print(f"Total quantity      {df.order_quantity.sum():,}")
    print(f"Average order value ${revenue / orders:,.0f}")

    # --- Time trend
    monthly = df.groupby("month").line_total.sum()
    fig, ax = plt.subplots(figsize=(11, 4.5))
    ax.plot(monthly.index, monthly.values / 1e6, marker="o", color="#2563EB")
    ax.set(title="Monthly revenue", ylabel="USD millions")
    save(fig, "monthly_revenue.png")

    yearly = summarise(df, "year").sort_index()
    print("\n=== REVENUE BY YEAR (2018 has January and February only) ===")
    print(yearly.round(1))
    jan_feb = df[df.order_date.dt.month <= 2].groupby("year").line_total.sum()
    print("\nJan-Feb revenue by year (like-for-like):")
    print((jan_feb / 1e6).round(1))

    by_month = df[df.year < 2018].groupby([df.order_date.dt.month, "year"]).line_total.sum().groupby(level=0).mean()
    print(f"\nSeasonality (2014-2017 average): best month {by_month.idxmax()}, weakest month {by_month.idxmin()}")
    per_day = df[df.year < 2018].groupby(df.order_date.dt.month).line_total.sum() / (
        df[df.year < 2018].groupby(df.order_date.dt.month).order_date.nunique())
    print(f"Average revenue per day by month ranges {per_day.min() / 1e3:,.0f}K to {per_day.max() / 1e3:,.0f}K "
          "(a short February explains its low total)")

    # --- Product, customer, region and channel
    products = summarise(df, "product_name")
    customers = summarise(df, "customer_name")
    regions = summarise(df, "region")
    states = summarise(df, "state")
    channels = summarise(df, "channel")

    for title, table in [("TOP 10 PRODUCTS", products.head(10)), ("BOTTOM 5 PRODUCTS", products.tail(5)),
                         ("TOP 10 CUSTOMERS", customers.head(10)), ("BOTTOM 5 CUSTOMERS", customers.tail(5)),
                         ("REGIONS", regions), ("TOP 10 STATES", states.head(10)), ("CHANNELS", channels)]:
        print(f"\n=== {title} ===")
        print(table.round(1))

    bar_chart(products.revenue.head(10), "Top 10 products by revenue", "top_products.png")
    bar_chart(customers.revenue.head(10), "Top 10 customers by revenue", "top_customers.png", "#7C3AED")
    bar_chart(regions.revenue, "Revenue by region", "regions.png", "#059669")
    bar_chart(states.revenue.head(10), "Top 10 states by revenue", "top_states.png", "#059669")
    bar_chart(channels.revenue, "Revenue by sales channel", "channels.png", "#D97706")

    # --- Distribution and price/margin relationship
    fig, ax = plt.subplots(figsize=(9, 4.5))
    sns.histplot(df.line_total, bins=50, ax=ax, color="#2563EB")
    ax.set(title="Distribution of order-line value", xlabel="Line total (USD)", ylabel="Order lines")
    save(fig, "line_value_distribution.png")

    fig, ax = plt.subplots(figsize=(9, 5))
    sample = df.sample(4000, random_state=42)
    sns.scatterplot(x=sample.unit_price, y=100 * sample.profit / sample.line_total,
                    ax=ax, s=8, alpha=0.4, color="#7C3AED")
    ax.set(title="Unit price vs margin % (sample of 4,000 lines)", xlabel="Unit price (USD)", ylabel="Margin %")
    save(fig, "price_vs_margin.png")

    # --- Customer concentration
    share = customers.revenue.cumsum() / revenue
    n80 = int((share < 0.8).sum()) + 1

    # --- 2017 actual vs budget
    actual = df[df.year == 2017].groupby("product_name").line_total.sum()
    budget = df.drop_duplicates("product_name").set_index("product_name").budget_2017
    bva = pd.DataFrame({"actual": actual, "budget": budget})
    bva["variance_pct"] = 100 * (bva.actual / bva.budget - 1)
    print("\n=== 2017 ACTUAL vs BUDGET (caveat: scales differ, see note) ===")
    print(bva.sort_values("variance_pct").round(1))

    print("\n=== BUSINESS INSIGHTS ===")
    insights = [
        f"Revenue of {money(revenue)} with {money(profit)} gross profit ({100 * profit / revenue:.1f}% margin).",
        f"Top product is {products.index[0]} ({money(products.revenue.iloc[0])}, "
        f"{100 * products.revenue.iloc[0] / revenue:.1f}% of revenue); top 3 products give "
        f"{100 * products.revenue.head(3).sum() / revenue:.1f}%.",
        f"Top customer is {customers.index[0]} ({money(customers.revenue.iloc[0])}). "
        f"{n80} of {len(customers)} customers make up 80% of revenue.",
        f"{regions.index[0]} is the largest region ({100 * regions.revenue.iloc[0] / revenue:.1f}% of revenue); "
        f"{states.index[0]} is the largest state.",
        f"{channels.index[0]} is the largest channel ({100 * channels.revenue.iloc[0] / revenue:.1f}%); "
        f"{channels.margin_pct.idxmax()} has the highest margin ({channels.margin_pct.max():.1f}%).",
        f"Data caveat: 2017 sales ({money(bva.actual.sum())}) are {bva.actual.sum() / bva.budget.sum():.1f}x "
        f"the 2017 budget ({money(bva.budget.sum())}), so the budget sheet is not comparable without clarification.",
    ]
    for i, line in enumerate(insights, 1):
        print(f"{i}. {line}")
    print(f"\nCharts saved to {IMAGES}")


def main():
    if not DB["password"]:
        sys.exit("PG_PASSWORD is empty. Add it to the .env file.")
    ensure_database()
    engine = get_engine()
    if "--reload" in sys.argv or not inspect(engine).has_table("fact_sales"):
        load_to_postgres(engine, read_and_clean())
    else:
        read_and_clean()  # still print the data-quality report
    analyse(load_from_postgres(engine))


if __name__ == "__main__":
    main()
