-- Hometown Pulse Sentinel · the "before it happens" tools (2 read-only Unity Catalog functions).
-- Used by the Agent Bricks agent in agent/sentinel and, optionally, by the Genie agent.
-- Read-only (SELECT only), employee IDs only. A forecast or a pre-close check is a lead for a manager, never proof.
--
-- Why these risks: backtest on 4 unseen weeks (agent/prevention_backtest.sql, cutoff Jul 23, 2026). Watching the
-- top 10% of store-shifts this forecast picks caught 100% of self-approvals, 46% of checks open 6 h+, 32% of walkouts
-- and 30% of comp flags, vs 46% / 20% / 18% / 22% for the busiest 10% of shifts. Big voids and big card tips were not
-- predictable beyond volume (25-28% vs 24%), so they stay with after-the-fact review.

-- ── 1 · shift_outlook(store, date) — "What should we watch tomorrow?" ──────────────────────────────────────────────
-- One row per store x shift for the date ('YYYY-MM-DD' text, so Genie can call it; default: the day after the last data day), ranked by expected risk:
-- expected checks, expected self-approvals / 6-hour checks / walkouts / comp flags, the main risk, the preventive
-- action and its owner, and the watch-list servers who usually work that shift.
CREATE OR REPLACE FUNCTION workspace.applebees_prod.shift_outlook(
  store_id BIGINT DEFAULT NULL, for_date STRING DEFAULT NULL, top_n INT DEFAULT 10)
RETURNS TABLE (rank INT, for_date DATE, day_name STRING, location_id BIGINT, store_name STRING, shift STRING,
               expected_checks DOUBLE, exp_self_approvals DOUBLE, exp_open_6h DOUBLE, exp_walkouts DOUBLE,
               exp_comp_flags DOUBLE, main_risk STRING, prevent_action STRING, owner STRING,
               servers_on_watch STRING, basis STRING)
COMMENT 'Forecast for a date (default: the next day): which store shifts carry the most predictable risk (self-approvals, checks open 6 h+, walkouts, comp flags), the preventive action and owner, and the watch-list servers who usually work that shift. Based on the last 8 weeks; backtested on unseen weeks. A forecast of where to look, never proof.'
RETURN
  WITH d AS (
    -- A date outside the forecast window (the 7 days after the last data day) falls back to the next data day.
    SELECT CASE WHEN try_to_date(shift_outlook.for_date) BETWEEN max(business_date) + 1 AND max(business_date) + 7
                THEN try_to_date(shift_outlook.for_date) ELSE max(business_date) + 1 END AS fd,
           max(business_date) AS last_day
    FROM workspace.applebees_prod.mv_check_flags),
  c AS (
    SELECT f.location_id, x.day_of_week, x.daypart, f.server_employee_id, f.business_date,
           CAST(f.flag_d2_self_approved_discount OR f.flag_v1_self_approved_void AS INT) AS a,
           CAST(f.flag_h2_open_over_6h AS INT) AS o,
           CAST(f.flag_d5_walkout AS INT) AS w,
           CAST(f.flag_d1_heavy_manager_comp OR f.flag_p3_cash_heavy_comp OR f.flag_p1_comp_and_tip
                OR f.flag_d3_round_dollar_comp AS INT) AS k
    FROM workspace.applebees_prod.mv_check_flags f
    JOIN workspace.applebees_prod.mv_check_context x USING (check_key)
    CROSS JOIN d
    WHERE f.business_date > d.last_day - INTERVAL 56 DAYS
      AND (shift_outlook.store_id IS NULL OR f.location_id = shift_outlook.store_id)),
  rates AS (
    SELECT location_id, daypart, avg(a) AS ra, avg(o) AS ro, avg(w) AS rw, avg(k) AS rk
    FROM c GROUP BY location_id, daypart),
  vol AS (
    SELECT location_id, day_of_week, daypart, count(*) / count(DISTINCT business_date) AS busy
    FROM c GROUP BY location_id, day_of_week, daypart),
  fc AS (
    SELECT d.fd, v.location_id, v.daypart, v.busy, v.busy * r.ra AS ea, v.busy * r.ro AS eo,
           v.busy * r.rw AS ew, v.busy * r.rk AS ek
    FROM vol v JOIN rates r USING (location_id, daypart) CROSS JOIN d
    WHERE v.day_of_week = dayofweek(d.fd)),
  scored AS (
    SELECT *, 3 * ea + 3 * ew + eo + 2 * ek AS score,
           CASE WHEN greatest(3 * ea, 3 * ew, eo, 2 * ek) = 0 THEN 'NONE'
                WHEN greatest(3 * ea, 3 * ew, eo, 2 * ek) = 3 * ea THEN 'SELF_APPROVAL'
                WHEN greatest(3 * ea, 3 * ew, eo, 2 * ek) = 3 * ew THEN 'WALKOUT'
                WHEN greatest(3 * ea, 3 * ew, eo, 2 * ek) = eo THEN 'OPEN_6H'
                ELSE 'COMPS' END AS main_risk
    FROM fc),
  ranked AS (SELECT *, CAST(row_number() OVER (ORDER BY score DESC, location_id, daypart) AS INT) AS rk FROM scored),
  wl AS (
    SELECT server_employee_id, location_id FROM workspace.applebees_prod.gold_watch_list
    WHERE on_watch AND cutoff = (SELECT max(cutoff) FROM workspace.applebees_prod.gold_watch_list)),
  sd AS (
    SELECT location_id, daypart, server_employee_id, count(*) AS n,
           sum(count(*)) OVER (PARTITION BY server_employee_id) AS tot
    FROM c WHERE server_employee_id IS NOT NULL GROUP BY location_id, daypart, server_employee_id),
  ws AS (
    SELECT sd.location_id, sd.daypart,
           array_join(slice(array_sort(collect_list(CAST(sd.server_employee_id AS STRING))), 1, 3), ', ') AS ids
    FROM sd JOIN wl USING (server_employee_id, location_id)
    WHERE sd.n >= 0.2 * sd.tot
    GROUP BY sd.location_id, sd.daypart)
  SELECT r.rk, r.fd, date_format(r.fd, 'EEEE'), r.location_id, coalesce(l.location_name, 'Store'), r.daypart,
         round(r.busy, 0), round(r.ea, 1), round(r.eo, 1), round(r.ew, 1), round(r.ek, 1), r.main_risk,
         CASE r.main_risk
           WHEN 'SELF_APPROVAL' THEN 'Before the shift: require a second manager\'s PIN for discounts and voids in the POS. Until it is on, the manager on duty reviews every self-approved line at close.'
           WHEN 'WALKOUT' THEN 'The manager on duty covers the door at the rush and asks servers to present the check promptly; every walkout is logged with the table and the server.'
           WHEN 'OPEN_6H' THEN 'At shift change, the manager closes or reassigns every check still open: none carries into the next shift.'
           WHEN 'COMPS' THEN 'The manager on duty approves every guest comp of $25 or more in this shift, with a reason.'
           ELSE 'No predictable risk above zero for this shift.' END,
         CASE r.main_risk WHEN 'SELF_APPROVAL' THEN 'GM + POS admin' WHEN 'NONE' THEN '' ELSE 'Manager on duty' END,
         coalesce(ws.ids, 'none'),
         'Expected = this store and shift\'s rate over the last 8 weeks x its usual checks on this weekday. Backtest on 4 unseen weeks: the top 10% of shifts held 100% of self-approvals, 46% of 6-hour checks and 32% of walkouts (busiest shifts: 46%, 20%, 18%). Where to look, never proof.'
  FROM ranked r
  LEFT JOIN workspace.applebees_prod.mv_dim_location l ON l.location_id = r.location_id
  LEFT JOIN ws ON ws.location_id = r.location_id AND ws.daypart = r.daypart
  WHERE r.rk <= shift_outlook.top_n
  ORDER BY r.rk;

-- ── 2 · check_before_close(...) — "Is this check OK to close?" ─────────────────────────────────────────────────────
-- A check still open, described by the register (or by a person in the chat): which of the 13 red-flag rules it
-- would trip (same thresholds as the pipeline), how its staff discount compares with what the Random Forest calls
-- normal for that store, hour, channel and bill, the server's current standing, and the action before closing.
-- discount_type: MANAGER_COMP, SERVICE_RECOVERY, EMPLOYEE_MEAL or PROMOTION.
CREATE OR REPLACE FUNCTION workspace.applebees_prod.check_before_close(
  store_id BIGINT, bill DOUBLE, discount_amt DOUBLE DEFAULT 0, discount_type STRING DEFAULT 'MANAGER_COMP',
  approved_by_self BOOLEAN DEFAULT FALSE, void_amt DOUBLE DEFAULT 0, tip_amt DOUBLE DEFAULT 0,
  paid_cash BOOLEAN DEFAULT FALSE, minutes_open DOUBLE DEFAULT 45, open_hour INT DEFAULT 19,
  channel STRING DEFAULT 'DINE_IN', server_id BIGINT DEFAULT NULL)
RETURNS TABLE (decision STRING, risk_points INT, rules_tripped STRING, normal_staff_discount DOUBLE,
               discount_vs_normal STRING, server_context STRING, action STRING, note STRING)
COMMENT 'Pre-close check: describe a check that is still open (store, bill, discount and its type, who approved it, voids, tip, cash, minutes open, hour, channel, optional server) and get STOP / CAUTION / OK, the red-flag rules it would trip, the normal staff discount for that context (Random Forest), the server\'s standing and the action before closing. Same thresholds as the pipeline. A lead for the manager, never proof.'
RETURN
  WITH p AS (
    SELECT upper(check_before_close.discount_type) IN ('MANAGER_COMP', 'SERVICE_RECOVERY') AS is_comp,
           upper(check_before_close.discount_type) IN ('MANAGER_COMP', 'SERVICE_RECOVERY', 'EMPLOYEE_MEAL') AS is_staff,
           check_before_close.discount_amt AS amt, check_before_close.bill AS b,
           coalesce(check_before_close.void_amt, 0) AS v, coalesce(check_before_close.tip_amt, 0) AS t,
           check_before_close.open_hour AS h, upper(check_before_close.channel) AS ch,
           check_before_close.minutes_open AS m),
  g AS (SELECT *, CASE WHEN is_comp THEN amt ELSE 0 END AS gc FROM p),
  normal AS (
    SELECT avg(r.expected_rf) AS nd, count(*) AS n
    FROM workspace.applebees_prod.gold_rf_check_scores r
    JOIN workspace.applebees_prod.mv_check_flags f ON f.check_key = r.check_key
    CROSS JOIN g
    WHERE f.location_id = check_before_close.store_id AND f.channel = g.ch
      AND abs(f.open_hour - g.h) <= 1 AND f.gross_sales BETWEEN 0.7 * g.b AND 1.3 * g.b),
  rules AS (
    SELECT g.*, normal.nd, normal.n,
      filter(array(
        CASE WHEN g.b > 0 AND g.gc >= 0.5 * g.b AND g.gc >= 25 THEN named_struct('r', 'D1 Heavy manager comp', 'p', IF(g.gc >= 40, 3, 2)) END,
        CASE WHEN check_before_close.approved_by_self AND g.amt > 0 THEN named_struct('r', 'D2 Self-approved discount', 'p', 3) END,
        CASE WHEN g.is_comp AND g.amt >= 10 AND g.amt = round(g.amt) THEN named_struct('r', 'D3 Round-dollar comp', 'p', 1) END,
        CASE WHEN g.gc > 0 AND (g.h >= 22 OR g.h < 4) THEN named_struct('r', 'D4 Late-night comp', 'p', 1) END,
        CASE WHEN check_before_close.approved_by_self AND g.v > 0 THEN named_struct('r', 'V1 Self-approved void', 'p', 3) END,
        CASE WHEN g.v >= 0.5 * g.b AND g.v >= 30 THEN named_struct('r', 'V2 Big void', 'p', IF(g.v >= 50, 3, 2)) END,
        CASE WHEN g.b > 0 AND g.gc >= 0.5 * g.b AND g.t > 0 THEN named_struct('r', 'P1 Comp and tip', 'p', 3) END,
        CASE WHEN NOT check_before_close.paid_cash AND g.b - g.amt - g.v > 0 AND g.t >= 0.5 * (g.b - g.amt - g.v) AND g.t >= 20
             THEN named_struct('r', 'P2 Oversized card tip', 'p', IF(g.t >= 30, 3, 2)) END,
        CASE WHEN check_before_close.paid_cash AND g.b > 0 AND g.gc >= 0.5 * g.b AND g.gc >= 25
             THEN named_struct('r', 'P3 Cash-heavy comp', 'p', IF(g.gc >= 40, 3, 2)) END,
        CASE WHEN g.ch = 'DINE_IN' AND g.m < 3 AND g.amt + g.v >= 5 THEN named_struct('r', 'H1 Quick close with a discount or void', 'p', 2) END,
        CASE WHEN g.m > 360 AND NOT (upper(check_before_close.discount_type) = 'EMPLOYEE_MEAL' AND g.gc = 0)
             THEN named_struct('r', 'H2 Open over 6 hours', 'p', IF(g.m > 480, 2, 1)) END,
        CASE WHEN g.is_staff AND normal.n >= 20 AND g.amt - normal.nd >= 25 AND g.amt >= 3 * normal.nd
             THEN named_struct('r', 'D6 Far above the normal discount for this context', 'p', 2) END
      ), x -> x IS NOT NULL) AS hits
    FROM g CROSS JOIN normal),
  srv AS (
    SELECT max(concat('Server ', s.server_employee_id, ': tier ', s.flag_tier, ' (', round(s.ratio_vs_peers, 1),
                      'x the median server of their store)')) AS tier_txt
    FROM workspace.applebees_prod.mv_server_flags s WHERE s.server_employee_id = check_before_close.server_id),
  wat AS (
    SELECT max(w.why_watch) AS why FROM workspace.applebees_prod.gold_watch_list w
    WHERE w.server_employee_id = check_before_close.server_id AND w.on_watch
      AND w.cutoff = (SELECT max(cutoff) FROM workspace.applebees_prod.gold_watch_list))
  SELECT
    CASE WHEN exists(hits, x -> x.p >= 3) OR aggregate(hits, 0, (acc, x) -> acc + x.p) >= 4 THEN 'STOP'
         WHEN size(hits) > 0 THEN 'CAUTION' ELSE 'OK' END,
    CAST(aggregate(hits, 0, (acc, x) -> acc + x.p) AS INT),
    coalesce(nullif(array_join(transform(hits, x -> x.r), ' · '), ''), 'none'),
    round(nd, 2),
    CASE WHEN NOT is_staff THEN 'not a staff discount (promotion): not compared'
         WHEN n < 20 OR nd IS NULL THEN 'too few similar checks to compare'
         WHEN nd <= 0.5 THEN concat('$', round(amt, 2), ' given where staff discounts are normally near $0')
         ELSE concat(round(amt / nd, 1), 'x the normal $', round(nd, 2), ' for this store, hour, channel and bill') END,
    CASE WHEN check_before_close.server_id IS NULL THEN 'no server given'
         ELSE concat(coalesce((SELECT tier_txt FROM srv), concat('Server ', check_before_close.server_id, ': no standing on file')),
                     coalesce(concat(' · on the watch list: ', (SELECT why FROM wat)), '')) END,
    CASE WHEN exists(hits, x -> x.r LIKE 'D2%' OR x.r LIKE 'V1%')
           THEN 'Before closing: a second manager approves this discount or void with their own PIN.'
         WHEN exists(hits, x -> x.p >= 3) OR aggregate(hits, 0, (acc, x) -> acc + x.p) >= 4
           THEN 'Before closing: the manager on duty reviews the check with the server and records a reason.'
         WHEN size(hits) > 0 THEN 'OK to close; the manager on duty glances at it in the end-of-shift report.'
         ELSE 'OK to close.' END,
    'Same thresholds as the daily red flags. A pre-close prompt for the manager, never proof.'
  FROM rules;

