-- Genie Agent tools: 2 read-only Unity Catalog functions (SQL table functions).
-- Create them once per schema in the SQL editor (or with the job), then attach them in the Genie Agent:
-- Configure → Instructions → SQL functions → add workspace.applebees_prod.why_flagged and .audit_brief.
-- Read-only (SELECT only), employee IDs only, every row is evidence that can be checked.

-- ── 1 · why_flagged(server) — "Why is server 900001 flagged?" ───────────────────────────────────────────────────────
-- Returns the server's summary (row_type = 'SUMMARY') followed by their highest-scoring flagged checks
-- (row_type = 'CHECK'), each with its red flags and money, so every statement in the answer cites a row.
CREATE OR REPLACE FUNCTION workspace.applebees_prod.why_flagged(server_id BIGINT, max_checks INT DEFAULT 10)
RETURNS TABLE (row_type STRING, server_employee_id BIGINT, location_id BIGINT, detail STRING, business_date DATE,
               check_id BIGINT, flags STRING, money_questioned DOUBLE, expected_discount DOUBLE)
COMMENT 'Why a server is flagged: tier vs the other servers of their store, top red flags, the Random Forest given vs expected (all 115 days, plus August on unseen data), and the exact checks to review. Read-only; a lead for review, never proof.'
RETURN
  SELECT 'SUMMARY', s.server_employee_id, s.primary_location_id,
         concat('Tier ', s.flag_tier, ': ', round(s.points_per_100, 1), ' red-flag points per 100 checks vs ',
                round(s.peer_median_points_per_100, 1), ' for the median server of the same store (',
                round(s.ratio_vs_peers, 1), 'x). ', s.n_flagged_checks, ' of ', s.n_checks, ' checks flagged, $',
                round(s.money_questioned_flagged), ' in discounts and voids on them. Top flags: ',
                coalesce(nullif(array_join(s.top_flags, ', '), ''), 'none'), '.',
                CASE WHEN s.is_manager_server
                     THEN concat(' Also approves discounts/voids for other staff (', s.approvals_for_others,
                                 ' lines): a manager-server. Their ', s.self_approval_checks,
                                 ' self-approved checks are a store control gap (segregation of duties, owner GM + POS',
                                 ' admin) and are not counted in this tier.')
                     ELSE '' END,
                coalesce(CASE WHEN ra.given = 0
                              THEN concat(' Random Forest, all 115 days: no staff comps (manager comp, service',
                                          ' recovery, employee meal) vs $', round(ra.expected_rf),
                                          ' expected; their discounts are promotions or none.')
                              ELSE concat(' Random Forest, all 115 days (the dashboard figure): gave $', round(ra.given),
                                          ' vs $', round(ra.expected_rf), ' expected for the same checks (',
                                          round(ra.given / nullif(ra.expected_rf, 0), 1), 'x).') END, ''),
                coalesce(concat(' August only (unseen data): $', round(r.given), ' vs $', round(r.expected_rf),
                                ' expected (staff discounts rose about 17% chain-wide by August, so every August',
                                ' ratio runs about 16% high; the ranking is unaffected).'), '')),
         CAST(NULL AS DATE), CAST(NULL AS BIGINT), CAST(NULL AS STRING), s.money_questioned_flagged, ra.expected_rf
  FROM workspace.applebees_prod.mv_server_flags s
  LEFT JOIN workspace.applebees_prod.gold_rf_server_scores ra
         ON ra.server_employee_id = s.server_employee_id AND ra.period = 'all_days'
  LEFT JOIN workspace.applebees_prod.gold_rf_server_scores r
         ON r.server_employee_id = s.server_employee_id AND r.period = 'test_aug'
  WHERE s.server_employee_id = why_flagged.server_id
  UNION ALL
  SELECT 'CHECK', c.server_employee_id, c.location_id, concat(c.n_flags, ' red flag(s), ', c.flag_points, ' points'),
         c.business_date, c.check_id, array_join(c.flags, ' · '), c.money_questioned, f.expected_rf
  FROM (SELECT *, row_number() OVER (ORDER BY flag_points DESC, money_questioned DESC) AS rk
        FROM workspace.applebees_prod.mv_check_flags
        WHERE server_employee_id = why_flagged.server_id AND n_flags >= 1) c
  LEFT JOIN workspace.applebees_prod.gold_rf_check_scores f ON f.check_key = c.check_key
  WHERE c.rk <= why_flagged.max_checks;

-- ── 2 · audit_brief(store) — "Give me an audit brief for store 87" ─────────────────────────────────────────────────
-- Returns the store's summary (row_type = 'STORE'), its servers to review (row_type = 'SERVER', RED then AMBER) and
-- one line on the control failures of the last 7 days (row_type = 'CONTROL').
CREATE OR REPLACE FUNCTION workspace.applebees_prod.audit_brief(store_id BIGINT, max_servers INT DEFAULT 5)
RETURNS TABLE (row_type STRING, location_id BIGINT, server_employee_id BIGINT, detail STRING, flags STRING,
               money_questioned DOUBLE)
COMMENT 'Audit brief for one store: tier vs the chain, top red flags, the servers to review first and recent self-approvals. Read-only; leads for review, never proof.'
RETURN
  SELECT 'STORE', st.location_id, CAST(NULL AS BIGINT),
         concat(coalesce(l.location_name, 'Store'), ' · tier ', st.flag_tier, ' · rank ', st.flag_rank, ' of ',
                (SELECT count(*) FROM workspace.applebees_prod.mv_store_flags), ' · ', round(st.ratio_vs_chain, 2),
                'x the chain median red-flag rate · ', st.n_flagged_checks, ' flagged checks of ', st.n_checks,
                ' · self-approved voids/discounts: ', st.n_v1 + st.n_d2),
         array_join(st.top_flags, ', '), st.money_questioned_flagged
  FROM workspace.applebees_prod.mv_store_flags st
  LEFT JOIN workspace.applebees_prod.mv_dim_location l ON l.location_id = st.location_id
  WHERE st.location_id = audit_brief.store_id
  UNION ALL
  SELECT 'SERVER', v.primary_location_id, v.server_employee_id,
         concat('Tier ', v.flag_tier, ' · ', round(v.ratio_vs_peers, 1), 'x the median server of this store · ',
                v.n_flagged_checks, ' flagged checks of ', v.n_checks),
         array_join(v.top_flags, ', '), v.money_questioned_flagged
  FROM (SELECT *, row_number() OVER (ORDER BY CASE flag_tier WHEN 'RED' THEN 0 WHEN 'AMBER' THEN 1 ELSE 2 END,
                                              ratio_vs_peers DESC) AS rk
        FROM workspace.applebees_prod.mv_server_flags
        WHERE primary_location_id = audit_brief.store_id AND flag_tier IN ('RED', 'AMBER')) v
  WHERE v.rk <= audit_brief.max_servers
  UNION ALL
  SELECT 'CONTROL', x.location_id, CAST(NULL AS BIGINT),
         concat(sum(x.n), ' self-approved void(s) or discount(s) in the last 7 days, by ', count(*), ' employee(s). ',
                'Most: ', array_join(slice(transform(array_sort(collect_list(named_struct('n', -x.n, 'id', x.server_employee_id))),
                                                     e -> concat(coalesce(string(e.id), 'unknown'), ' (', -e.n, ')')), 1, 5), ', '),
                '. Likely a POS setting that lets staff approve themselves: check it with the store manager.'),
         'V1 Self-approved void · D2 Self-approved discount', sum(x.money)
  FROM (SELECT c.location_id, c.server_employee_id, count(*) AS n, sum(c.money_questioned) AS money
        FROM workspace.applebees_prod.mv_check_flags c
        WHERE c.location_id = audit_brief.store_id
          AND (c.flag_v1_self_approved_void OR c.flag_d2_self_approved_discount)
          AND c.business_date > (SELECT max(business_date) FROM workspace.applebees_prod.mv_check_flags) - INTERVAL 7 DAYS
        GROUP BY c.location_id, c.server_employee_id) x
  GROUP BY x.location_id;
