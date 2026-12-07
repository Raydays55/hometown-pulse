-- Hometown Pulse Sentinel: the shifts to watch today, with the action and the owner. Leads for review, never proof.
SELECT rank, day_name, store_name, location_id, shift, main_risk,
       round(exp_self_approvals, 1) AS exp_self_approvals, round(exp_open_6h, 1) AS exp_open_6h,
       round(exp_walkouts, 1) AS exp_walkouts, round(exp_comp_flags, 1) AS exp_comp_flags,
       prevent_action, owner
FROM workspace.applebees_prod.shift_outlook(top_n => 10)
WHERE main_risk <> 'NONE'
ORDER BY rank
