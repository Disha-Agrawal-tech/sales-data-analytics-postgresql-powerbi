# Sales Data Analytics: PostgreSQL, Python and Power BI

End-to-end analysis of 64,104 sales lines (January 2014 to February 2018): data cleaning, a PostgreSQL star schema, SQL and Python analysis, and a three-page interactive Power BI dashboard.

![Executive overview](images/dashboard_overview.png)

## Results
| Measure | Value |
|---|---|
| Total revenue | $1,235,968,899 |
| Gross profit | $461,772,579 |
| Gross margin | 37.36% |
| Orders | 64,003 |
| Units sold | 541,146 |
| Average order value | $19,311 |
| Customers | 175 |
| Products | 30 |

## Key insights
- The business is flat: full-year revenue stayed between $293.8M and $298.4M from 2014 to 2017. January-February 2018 is 6.3% above the same months of 2017.
- Two products carry a large share: Product 26 and Product 25 together deliver 18.4% of revenue.
- Margins are even. Product margins range only from 34.4% (Product 12) to 40.0% (Product 9), so volume drives profit more than pricing differences.
- Customer risk is low: the largest customer is about 1% of revenue, the top 10 are 8.8%, and it takes 130 of 175 customers to reach 80%.
- California alone is 18.5% of revenue and the West is the largest region at 30.1%; the Northeast is smallest at 16.9%.
- Wholesale is 54.1% of revenue. Export is the smallest channel but has the highest margin (38.0%), although the gap between channels is only one point.
- There is no clear seasonality. February has the lowest total only because it is shorter.

## Tools
PostgreSQL 19, Python 3.12 (pandas, numpy, matplotlib, seaborn, SQLAlchemy, psycopg2), Power BI Desktop (DAX).

## Dataset
`Regional Sales Dataset.xlsx` from [pik1989/Sales-Analysis](https://github.com/pik1989/Sales-Analysis), the repository linked by the reference [tutorial](https://www.youtube.com/watch?v=LOPnZclka0o). The tutorial uses MySQL; this project uses PostgreSQL with its own queries and dashboard design. The raw Excel file is not included; `sales_analysis.pbix` holds an imported copy of the data.

## Workflow
Excel -> Python cleaning -> PostgreSQL (`fact_sales` + 3 dimensions) -> SQL analysis -> Python EDA -> Power BI

## Repository
| File | Purpose |
|---|---|
| `sales_analysis.py` | Creates the database, loads and cleans data, runs EDA, saves charts |
| `sales_analysis.sql` | Reporting view and business queries (CTEs, window functions, subqueries) |
| `sales_analysis.pbix` | Power BI dashboard (data included) |
| `sales_analysis.pbip` + folders | Same report in Power BI project (text) format |
| `Documentation/` | Project report and presentation |
| `images/` | Charts and dashboard screenshots |

## Setup
1. Install PostgreSQL, Python 3.12+ and Power BI Desktop.
2. Download the dataset into `data/Regional Sales Dataset.xlsx`.
3. Create a `.env` file in the project root:
```
PG_HOST=localhost
PG_PORT=5432
PG_USER=postgres
PG_PASSWORD=your_password
PG_DB=sales_analysis
```
4. Install packages and run:
```
pip install -r requirements.txt
python sales_analysis.py
psql -h localhost -U postgres -d sales_analysis -f sales_analysis.sql
```
Use `python sales_analysis.py --reload` to reload from Excel, then run the SQL file again.

5. Open `sales_analysis.pbix`. To refresh, choose the **Database** sign-in and enter your PostgreSQL credentials.

## Dashboard
![Product performance](images/dashboard_products.png)
![Customers and regions](images/dashboard_customers.png)

## Limitations
- The dataset comes from a tutorial repository and uses generic product names. It looks like sample data, so treat findings as a demonstration of method.
- Each order number appears on 6 rows with the same product, quantity and price but different dates and regions. An order is therefore defined here as order number + order date.
- Profit is gross profit (revenue minus unit cost x quantity). Discounts, shipping, tax and overheads are not in the data.
- 2018 contains only January and February.
- The tutorial's video transcript was not reviewed, so this project follows its stack and dataset, not its exact queries or dashboard.
