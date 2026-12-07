> **Superseded (Dec 4):** see [`GENIE_AGENT.md`](GENIE_AGENT.md). Kept for the Phase 1 history.

# Genie space setup — "Hometown Pulse Copilot"

Genie lets anyone ask questions in plain English and get SQL + answers over the tables you choose. For the EDA it shows
the "AI-powered" part of the challenge and is a great live demo (or screenshot) for the slides.

## 1. Create the space
1. Left sidebar → **Genie** → **New**.
2. **Data sources** → add these tables from `workspace.applebees` (fewer, well-described tables = better answers):
   - `gold_location_daily`
   - `gold_employee_risk_scores`
   - `gold_employee_features`
   - `gold_discount_catalog`
   - `gold_manager_approvals`
   - `silver_discounts`
   - `silver_voids`
   - `dim_location`
   - `dim_revenue_center`
   - `dq_results`
3. Compute: the default **Serverless Starter Warehouse**.
4. Title: `Hometown Pulse Copilot` · Description: `Ask about discounts, voids, tips and employee risk at RMH stores (Apr 28 – Aug 20, 2026).`

## 2. General instructions (paste into *Instructions → Text*)

```
You are a fraud and loss-prevention analyst for RMH, a casual-dining franchisee.
Data covers 2026-04-28 to 2026-08-20 (115 business days).

Business definitions:
- gross_sales = item prices before any discount. net_sales = after item and check discounts, before tax and tips.
- Discount rate = SUM(discount_amt) / SUM(gross_sales). Void rate = SUM(void_amt) / SUM(gross_sales).
  Tip rate = SUM(tip_amt) / SUM(net_sales). Always compute ratios as sum/sum, never average row-level percentages.
- discount_category values: MANAGER_COMP, SERVICE_RECOVERY, EMPLOYEE_MEAL, PROMO_LOYALTY, OTHER.
  "Discretionary" or "risky" discounts = MANAGER_COMP + SERVICE_RECOVERY + EMPLOYEE_MEAL.
- is_self_approved = the employee who applied a discount/void is also the approving manager.
- no_manager = discount recorded without an approving manager (manager_id = 0).
- gold_employee_risk_scores.risk_rank: 1 = highest combined risk. These are audit leads, NOT proof of fraud.
- Employees are identified only by employee_id. Never try to reveal names.
- Locations: join on location_id to dim_location and show location_name.
When asked about "fraud", "suspicious" or "risk", prefer gold_employee_risk_scores and silver_discounts.
Format money with $ and 0 decimals, rates as percentages with 2 decimals.
```

## 3. Example SQL (add under *Instructions → SQL queries*, "trusted" answers)

**Which locations have the highest discretionary discount rate?**
```sql
WITH g AS (SELECT location_id, sum(gross_sales) AS gross FROM workspace.applebees.gold_location_daily GROUP BY ALL),
     d AS (SELECT location_id, sum(discount_amt) AS disc FROM workspace.applebees.silver_discounts
           WHERE discount_category IN ('MANAGER_COMP', 'SERVICE_RECOVERY', 'EMPLOYEE_MEAL') GROUP BY ALL)
SELECT l.location_name, round(100 * d.disc / g.gross, 2) AS discretionary_discount_pct
FROM g JOIN d USING (location_id) JOIN workspace.applebees.dim_location l USING (location_id)
ORDER BY discretionary_discount_pct DESC LIMIT 10;
```

**Top servers to audit at a given location**
```sql
SELECT risk_rank, employee_id, n_checks, round(risk_score, 3) AS risk_score, top_reasons
FROM workspace.applebees.gold_employee_risk_scores
WHERE primary_location_name = :location_name
ORDER BY risk_rank LIMIT 10;
```

**Managers approving the most discretionary discounts**
```sql
SELECT manager_id, primary_location_id, n_approvals, round(approved_risky_amt) AS approved_risky_amt,
       n_employees, round(100 * top_employee_share, 1) AS pct_to_single_employee
FROM workspace.applebees.gold_manager_approvals
ORDER BY approved_risky_amt DESC LIMIT 15;
```

## 4. Sample questions (add as *Sample questions*; use them in the demo)
1. What was the total discount amount by discount category in July 2026?
2. Which 10 locations have the highest void rate?
3. Show the daily discretionary discount rate for store 32.
4. Who are the top 10 servers to audit and why?
5. How many discounts were self-approved, by location?
6. What share of WALKOUT discounts happen after 10 pm?
7. Which managers approve most of their discounts for a single employee?
8. Which data-quality rules failed or warned in the latest run?

## 5. Tips
- If an answer is wrong, click **Fix it / Add instruction** — Genie learns from corrected SQL.
- Table **comments** (set in notebooks 01–06) are read by Genie; adding column comments in Catalog Explorer (the "AI generate" button helps) improves answers further.
- Take screenshots of 2–3 good Q&As for the presentation.
