-- GOLD · mv_check_context — the FAIR COMPARISON engine (raised by Sun Holdings).
-- A server on busy Sunday dinners naturally gives more discounts than one on quiet Tuesday lunches. Each check gets a
-- context cell = store x day of week x daypart, and an EXPECTED discount/void = its gross sales x the cell's normal rate.
-- Servers are later judged on observed / expected (O/E), not on raw rates.
-- Dayparts by the hour the check was opened: LUNCH 5-14 · AFTERNOON 15-16 · DINNER 17-20 · LATE 21-4.
CREATE OR REFRESH MATERIALIZED VIEW mv_check_context
COMMENT 'GOLD. One row per check with its context cell (location x day_of_week x daypart) and EXPECTED discretionary discount / void values from that cell.'
AS WITH chk_disc AS (
  SELECT check_key,
         sum(CASE WHEN discount_category IN ('MANAGER_COMP', 'SERVICE_RECOVERY', 'EMPLOYEE_MEAL')
                  THEN discount_amt ELSE 0 END)                    AS risky_discount_amt,
         count(*)                                                 AS n_discounts
  FROM st_discounts WHERE has_value GROUP BY check_key
),
chk AS (
  SELECT c.brand, c.check_key, c.location_id, c.business_date, c.day_of_week, c.day_name, c.open_hour,
         CASE WHEN c.open_hour BETWEEN 5 AND 14  THEN 'LUNCH'
              WHEN c.open_hour BETWEEN 15 AND 16 THEN 'AFTERNOON'
              WHEN c.open_hour BETWEEN 17 AND 20 THEN 'DINNER'
              ELSE 'LATE' END                                     AS daypart,
         c.server_employee_id, c.gross_sales, c.void_amt, c.n_voids,
         coalesce(d.risky_discount_amt, 0)                        AS risky_discount_amt,
         coalesce(d.n_discounts, 0)                               AS n_discounts
  FROM st_checks_cleaned c LEFT JOIN chk_disc d ON c.check_key = d.check_key
  WHERE c.open_hour IS NOT NULL
),
cell AS (
  SELECT location_id, day_of_week, daypart,
         count(*)                                                 AS cell_checks,
         try_divide(sum(risky_discount_amt), sum(gross_sales))    AS cell_risky_rate,
         try_divide(sum(void_amt), sum(gross_sales))              AS cell_void_rate,
         avg(n_discounts)                                         AS cell_discounts_per_check,
         avg(n_voids)                                             AS cell_voids_per_check
  FROM chk GROUP BY ALL
)
SELECT chk.*, cell.cell_checks,
       chk.gross_sales * coalesce(cell.cell_risky_rate, 0)        AS exp_risky_discount_amt,
       chk.gross_sales * coalesce(cell.cell_void_rate, 0)         AS exp_void_amt,
       cell.cell_discounts_per_check                              AS exp_n_discounts,
       cell.cell_voids_per_check                                  AS exp_n_voids
FROM chk JOIN cell USING (location_id, day_of_week, daypart);
