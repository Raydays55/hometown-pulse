-- GOLD · mv_manager_approvals — who approves discounts, and for whom.
-- Value: a manager approving many discretionary discounts concentrated on one employee is a classic collusion signal.
CREATE OR REFRESH MATERIALIZED VIEW mv_manager_approvals
COMMENT 'GOLD. Discount approvals per manager (manager_id = 0 excluded). top_employee_share = share of approvals going to a single employee.'
AS WITH per_pair AS (
  SELECT manager_id, employee_id, count(*) AS n FROM st_discounts WHERE NOT no_manager AND has_value GROUP BY ALL
),
top_pair AS (
  SELECT manager_id, max(n) AS top_employee_n FROM per_pair GROUP BY manager_id
)
SELECT
  first(d.brand)                                                    AS brand,
  d.manager_id,
  mode(d.location_id)                                               AS primary_location_id,
  count(*)                                                          AS n_approvals,
  sum(d.discount_amt)                                               AS approved_amt,
  sum(CASE WHEN d.discount_category IN ('MANAGER_COMP', 'SERVICE_RECOVERY', 'EMPLOYEE_MEAL')
           THEN d.discount_amt ELSE 0 END)                          AS approved_risky_amt,
  count(DISTINCT d.employee_id)                                     AS n_employees,
  avg(CASE WHEN d.is_self_approved THEN 1 ELSE 0 END)               AS self_approved_rate,
  try_divide(max(t.top_employee_n), count(*))                       AS top_employee_share
FROM st_discounts d
JOIN top_pair t ON d.manager_id = t.manager_id
WHERE NOT d.no_manager AND d.has_value
GROUP BY d.manager_id;
