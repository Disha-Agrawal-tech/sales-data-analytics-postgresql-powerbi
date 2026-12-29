/* ============================================================================
   SALES ANALYSIS - PostgreSQL
   Database : sales_analysis   (tables are created by sales_analysis.py)
   Run      : psql -h localhost -U postgres -d sales_analysis -f sales_analysis.sql
   Star schema: fact_sales -> dim_customer, dim_product, dim_region
   Note: order_number repeats across dates, so one order = order_id (number + date).
   ============================================================================ */

-- ---------------------------------------------------------------------------
-- 0. Reporting view: one row per sales line with all descriptive columns (JOINs)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_sales AS
SELECT f.line_id, f.order_id, f.order_number, f.order_date, f.channel, f.warehouse_code,
       c.customer_name,
       p.product_name,
       r.city, r.state, r.region,
       f.order_quantity, f.unit_price, f.unit_cost,
       f.line_total                                                AS revenue,
       (f.order_quantity * f.unit_cost)::numeric(14,2)             AS total_cost,
       (f.line_total - f.order_quantity * f.unit_cost)::numeric(14,2) AS profit
FROM fact_sales f
JOIN dim_customer c ON c.customer_id = f.customer_id
JOIN dim_product  p ON p.product_id  = f.product_id
JOIN dim_region   r ON r.region_id   = f.region_id;

-- ---------------------------------------------------------------------------
-- 1. Data validation
-- ---------------------------------------------------------------------------
-- 1.1 Row counts: the view must keep every fact row
SELECT (SELECT COUNT(*) FROM fact_sales) AS fact_rows,
       (SELECT COUNT(*) FROM v_sales)    AS view_rows;

-- 1.2 Missing values in key columns
SELECT COUNT(*) FILTER (WHERE order_date  IS NULL) AS null_dates,
       COUNT(*) FILTER (WHERE customer_id IS NULL) AS null_customers,
       COUNT(*) FILTER (WHERE line_total  IS NULL) AS null_totals
FROM fact_sales;

-- 1.3 Exact duplicate business rows (expect to review, not blindly delete)
SELECT COUNT(*) AS duplicate_groups
FROM (SELECT 1
      FROM fact_sales
      GROUP BY order_number, order_date, customer_id, product_id, region_id,
               channel, order_quantity, unit_price
      HAVING COUNT(*) > 1) d;

-- ---------------------------------------------------------------------------
-- 2. Headline KPIs
-- ---------------------------------------------------------------------------
SELECT ROUND(SUM(revenue)::numeric, 2)                                   AS total_revenue,
       ROUND(SUM(profit), 2)                                             AS total_profit,
       ROUND(100 * SUM(profit) / SUM(revenue)::numeric, 2)               AS margin_pct,
       COUNT(DISTINCT order_id)                                          AS total_orders,
       SUM(order_quantity)                                               AS total_quantity,
       ROUND(SUM(revenue)::numeric / COUNT(DISTINCT order_id), 2)        AS avg_order_value
FROM v_sales;

-- ---------------------------------------------------------------------------
-- 3. How do sales change over time?
-- ---------------------------------------------------------------------------
-- 3.1 Yearly revenue with year-over-year growth (CTE + LAG window function).
--     2018 holds Jan-Feb only, so its growth figure is not comparable.
WITH yearly AS (
    SELECT EXTRACT(YEAR FROM order_date)::int AS year,
           SUM(revenue)::numeric AS revenue, SUM(profit) AS profit
    FROM v_sales
    GROUP BY 1)
SELECT year, ROUND(revenue) AS revenue, ROUND(profit) AS profit,
       ROUND(100 * (revenue / LAG(revenue) OVER (ORDER BY year) - 1), 2) AS yoy_growth_pct
FROM yearly
ORDER BY year;

-- 3.2 Like-for-like: January + February of every year
SELECT EXTRACT(YEAR FROM order_date)::int AS year, ROUND(SUM(revenue)::numeric) AS jan_feb_revenue
FROM v_sales
WHERE EXTRACT(MONTH FROM order_date) <= 2
GROUP BY 1
ORDER BY 1;

-- 3.3 Monthly trend with running total and 3-month moving average
WITH monthly AS (
    SELECT DATE_TRUNC('month', order_date)::date AS month, SUM(revenue)::numeric AS revenue
    FROM v_sales
    GROUP BY 1)
SELECT month,
       ROUND(revenue) AS revenue,
       ROUND(SUM(revenue) OVER (ORDER BY month)) AS running_total,
       ROUND(AVG(revenue) OVER (ORDER BY month ROWS BETWEEN 2 PRECEDING AND CURRENT ROW)) AS moving_avg_3m
FROM monthly
ORDER BY month;

-- ---------------------------------------------------------------------------
-- 4. Which products perform best?
-- ---------------------------------------------------------------------------
-- 4.1 Product ranking with share of total revenue
SELECT product_name,
       ROUND(SUM(revenue)::numeric) AS revenue,
       ROUND(SUM(profit))           AS profit,
       SUM(order_quantity)          AS quantity,
       RANK() OVER (ORDER BY SUM(revenue) DESC) AS revenue_rank,
       ROUND((100 * SUM(revenue) / SUM(SUM(revenue)) OVER ())::numeric, 2) AS revenue_share_pct
FROM v_sales
GROUP BY product_name
ORDER BY revenue_rank;

-- 4.2 Products earning more than the average product (subquery)
SELECT product_name, ROUND(SUM(revenue)::numeric) AS revenue
FROM v_sales
GROUP BY product_name
HAVING SUM(revenue) > (SELECT AVG(product_revenue)
                       FROM (SELECT SUM(revenue) AS product_revenue
                             FROM v_sales GROUP BY product_name) t)
ORDER BY revenue DESC;

-- ---------------------------------------------------------------------------
-- 5. Who are the most valuable customers?
-- ---------------------------------------------------------------------------
-- 5.1 Top 10 customers
SELECT customer_name, COUNT(DISTINCT order_id) AS orders,
       ROUND(SUM(revenue)::numeric) AS revenue, ROUND(SUM(profit)) AS profit
FROM v_sales
GROUP BY customer_name
ORDER BY revenue DESC
LIMIT 10;

-- 5.2 Customer value quartiles (NTILE): 1 = highest spenders
WITH spend AS (
    SELECT customer_name, SUM(revenue)::numeric AS revenue FROM v_sales GROUP BY 1),
tiers AS (
    SELECT *, NTILE(4) OVER (ORDER BY revenue DESC) AS quartile FROM spend)
SELECT quartile, COUNT(*) AS customers, ROUND(SUM(revenue)) AS revenue,
       ROUND(100 * SUM(revenue) / SUM(SUM(revenue)) OVER (), 1) AS share_pct
FROM tiers
GROUP BY quartile
ORDER BY quartile;

-- 5.3 How many customers make up 80% of revenue? (Pareto)
WITH spend AS (
    SELECT customer_name, SUM(revenue)::numeric AS revenue FROM v_sales GROUP BY 1),
cum AS (
    SELECT revenue,
           SUM(revenue) OVER (ORDER BY revenue DESC) - revenue AS revenue_before,
           SUM(revenue) OVER () AS total
    FROM spend)
SELECT COUNT(*) AS customers_for_80_pct
FROM cum
WHERE revenue_before < 0.8 * total;

-- ---------------------------------------------------------------------------
-- 6. Which regions, states and channels drive sales?
-- ---------------------------------------------------------------------------
SELECT region, ROUND(SUM(revenue)::numeric) AS revenue, ROUND(SUM(profit)) AS profit,
       ROUND((100 * SUM(revenue) / SUM(SUM(revenue)) OVER ())::numeric, 1) AS share_pct
FROM v_sales
GROUP BY region
ORDER BY revenue DESC;

-- 6.2 Top 3 states inside each region (PARTITION BY)
WITH s AS (
    SELECT region, state, SUM(revenue)::numeric AS revenue,
           DENSE_RANK() OVER (PARTITION BY region ORDER BY SUM(revenue) DESC) AS rnk
    FROM v_sales
    GROUP BY region, state)
SELECT region, rnk, state, ROUND(revenue) AS revenue
FROM s
WHERE rnk <= 3
ORDER BY region, rnk;

-- 6.3 Sales channel performance
SELECT channel, COUNT(DISTINCT order_id) AS orders,
       ROUND(SUM(revenue)::numeric) AS revenue,
       ROUND(100 * SUM(profit) / SUM(revenue)::numeric, 2) AS margin_pct
FROM v_sales
GROUP BY channel
ORDER BY revenue DESC;

-- ---------------------------------------------------------------------------
-- 7. 2017 actual vs budget, per product
--    Caveat: actuals are several times the budget, so confirm the budget's
--    unit/basis with its owner before drawing conclusions.
-- ---------------------------------------------------------------------------
WITH actual AS (
    SELECT product_id, SUM(line_total)::numeric AS actual_2017
    FROM fact_sales
    WHERE order_date >= DATE '2017-01-01' AND order_date < DATE '2018-01-01'
    GROUP BY product_id)
SELECT p.product_name,
       ROUND(a.actual_2017)          AS actual_2017,
       ROUND(p.budget_2017::numeric) AS budget_2017,
       ROUND(a.actual_2017 / p.budget_2017::numeric, 2) AS actual_to_budget_ratio
FROM dim_product p
LEFT JOIN actual a USING (product_id)
ORDER BY actual_to_budget_ratio;
