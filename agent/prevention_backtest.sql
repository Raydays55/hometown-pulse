-- Backtest of the shift forecast behind shift_outlook (run Dec 6, 2026 on prod; read-only).
-- Train: the 8 weeks May 29 - Jul 23, 2026. Test: the 4 unseen weeks Jul 24 - Aug 20 (14,071 store-shifts).
-- Forecast per store x weekday x shift = the store-shift rate (train) x its usual checks on that weekday (train).
-- Metric: share of the test weeks' events inside the top 10% of store-shifts by forecast, vs the busiest 10%.
-- Result: self-approvals 100% vs 46% · open 6 h+ 46% vs 20% · walkouts 32% vs 18% · comp flags 30% vs 22% ·
--         big voids 25% vs 24% · big card tips 28% vs 24%. Any flag (no D4): 25% vs 22% busiest, 10% random.
WITH c AS (
  SELECT f.location_id, f.business_date, x.day_of_week, x.daypart,
    CAST(f.flag_d2_self_approved_discount OR f.flag_v1_self_approved_void AS INT) self_appr,
    CAST(f.flag_d5_walkout AS INT) walkout, CAST(f.flag_h2_open_over_6h AS INT) open6h,
    CAST(f.flag_v2_big_void AS INT) bigvoid,
    CAST(f.flag_d1_heavy_manager_comp OR f.flag_p3_cash_heavy_comp OR f.flag_p1_comp_and_tip OR f.flag_d3_round_dollar_comp AS INT) comps,
    CAST(f.flag_p2_oversized_card_tip AS INT) bigtip
  FROM workspace.applebees_prod.mv_check_flags f JOIN workspace.applebees_prod.mv_check_context x USING (check_key)),
sh AS (SELECT location_id, business_date, day_of_week, daypart, count(*) n, sum(self_appr) a, sum(walkout) w,
              sum(open6h) o, sum(bigvoid) v, sum(comps) k, sum(bigtip) t FROM c GROUP BY ALL),
tr AS (SELECT * FROM sh WHERE business_date BETWEEN DATE'2026-05-29' AND DATE'2026-07-23'),
st AS (SELECT location_id, daypart, sum(a)/sum(n) ra, sum(w)/sum(n) rw, sum(o)/sum(n) ro, sum(v)/sum(n) rv,
              sum(k)/sum(n) rk, sum(t)/sum(n) rt FROM tr GROUP BY ALL),
cell AS (SELECT location_id, day_of_week, daypart, avg(n) busy FROM tr GROUP BY ALL),
te AS (SELECT t.*, coalesce(cell.busy,0) busy, coalesce(cell.busy,0)*coalesce(ra,0) pa, coalesce(cell.busy,0)*coalesce(rw,0) pw,
              coalesce(cell.busy,0)*coalesce(ro,0) po, coalesce(cell.busy,0)*coalesce(rv,0) pv,
              coalesce(cell.busy,0)*coalesce(rk,0) pk, coalesce(cell.busy,0)*coalesce(rt,0) pt
       FROM sh t LEFT JOIN cell USING (location_id, day_of_week, daypart) LEFT JOIN st USING (location_id, daypart)
       WHERE t.business_date > DATE'2026-07-23'),
r AS (SELECT *, percent_rank() OVER (ORDER BY busy DESC) rb, percent_rank() OVER (ORDER BY pa DESC) r1,
             percent_rank() OVER (ORDER BY pw DESC) r2, percent_rank() OVER (ORDER BY po DESC) r3,
             percent_rank() OVER (ORDER BY pv DESC) r4, percent_rank() OVER (ORDER BY pk DESC) r5,
             percent_rank() OVER (ORDER BY pt DESC) r6 FROM te)
SELECT 'self_approval' risk, sum(a) events, round(sum(CASE WHEN r1<.1 THEN a END)/sum(a),3) forecast_top10, round(sum(CASE WHEN rb<.1 THEN a END)/sum(a),3) busiest_top10 FROM r
UNION ALL SELECT 'walkout', sum(w), round(sum(CASE WHEN r2<.1 THEN w END)/sum(w),3), round(sum(CASE WHEN rb<.1 THEN w END)/sum(w),3) FROM r
UNION ALL SELECT 'open_6h', sum(o), round(sum(CASE WHEN r3<.1 THEN o END)/sum(o),3), round(sum(CASE WHEN rb<.1 THEN o END)/sum(o),3) FROM r
UNION ALL SELECT 'big_void', sum(v), round(sum(CASE WHEN r4<.1 THEN v END)/sum(v),3), round(sum(CASE WHEN rb<.1 THEN v END)/sum(v),3) FROM r
UNION ALL SELECT 'comp_flags', sum(k), round(sum(CASE WHEN r5<.1 THEN k END)/sum(k),3), round(sum(CASE WHEN rb<.1 THEN k END)/sum(k),3) FROM r
UNION ALL SELECT 'big_card_tip', sum(t), round(sum(CASE WHEN r6<.1 THEN t END)/sum(t),3), round(sum(CASE WHEN rb<.1 THEN t END)/sum(t),3) FROM r;
