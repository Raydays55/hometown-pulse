# Slide plan — EDA presentation (Applebee's AI-Powered Fraud Detection)

**Story (say it in the intro, repeat it in the close):**
> *Can we trust the evidence? → What does normal look like? → Where does money leak? → Who stands out — fairly?*

**Rules for every slide**
- The **title is the insight** (a full sentence), not a topic. ✅ "60% of discount dollars are decided by staff" ❌ "Discounts".
- One idea per slide, one or two charts max, big numbers. Charts are in `charts_final/`, the diagram in `slides_assets/`.
- Use Applebee's red for emphasis only; keep backgrounds white/light.
- Speak about the business first, the technique second.
- ~45–60 s per slide → 15 slides ≈ 12–14 min. Cut slides 9 or 12 if your slot is 10 min; move them to the appendix.

---

### 1 · Title
- **Finding the leaks: exploratory analysis for AI-powered fraud detection at RMH Applebee's**
- Team names · ITESM × Sun Holdings · Phase 1 — EDA

### 2 · The question we're answering
- Title: **"Which discounts, voids and tips look suspicious — and who should be audited first?"**
- In 115 days: **$3.0M** discounted, **$726K** voided, **$8.8M** in tips across **127** restaurants.
- Agenda = the 4 detective questions above.
- *Say:* "Theft in restaurants rarely looks like stealing cash. It looks like a discount, a void or a tip. Our job is to find the patterns."

### 3 · The data at a glance
- KPI tiles: **2.14M checks · 28.6M items · 127 stores · 115 days · $87.3M gross sales · 3,187 servers**
- Small "one check = a tree" diagram (copy from `EDA_GUIDE.md` section 1): Check → Items (→ item discounts), Discounts, Payments, Taxes, Voids.
- *Say:* "Each receipt is a nested JSON document — 10 GB in total. Every discount records who gave it and who approved it — that's what makes fraud detection possible."

### 4 · Our pipeline: medallion architecture on Databricks
- Visual: **`slides_assets/medallion_architecture.png`** (full slide).
- *Say, left to right:* "Raw files land in a Unity Catalog volume. **Bronze** keeps them as-is, loaded incrementally with Auto Loader. **Silver** unfolds each receipt into clean tables and runs 29 quality rules. **Gold** builds a behavior profile per server and adjusts for context. Everything is orchestrated as a Job and governed by Unity Catalog — no personal data stored."
- Optional: add the Job DAG / lineage screenshot when available (guide steps 6 & 9).

### 5 · Can we trust the evidence? Yes — and we checked
- Title: **"29 quality checks, 0 failures — payments reconcile to the cent on 100% of checks"**
- Visual: chart **01** (coverage) + a small table of findings:
  | Finding | Count | Meaning |
  |---|---|---|
  | Checks open > 6 h | 10,387 | possible "held open" pattern |
  | Self-approved discounts | 661 | control weakness |
  | Discounts without manager | 2.2% | control gap |
  | Discount > item price | 762 | error or abuse |
  | LoyaltyId empty | 100% | field unusable |
- *Say:* "Our quality layer even caught a bug in our own pipeline: check numbers repeat every day, so the key had to include the date. We fixed it before any analysis."

### 6 · What normal looks like
- Title: **"$733K a day, driven by dinner and weekends — peak on Mother's Day"**
- Visuals: charts **02** + **03** (and **04** if space).
- Key facts: peak **Sun May 10 ($1.4M)**; busiest **Fri 18:00**; **78% dine-in**, 12% delivery apps; payments **69% card, 16% cash**.
- *Say:* "We need a baseline before calling anything unusual."

### 7 · Where the discount dollars go
- Title: **"60% of discount dollars ($1.8M) are decided by staff, not by a coupon"**
- Visual: chart **05**.
- Key fact: the #1 discount is a generic **"MANAGER" comp — $367K**.
- *Say:* "Promotions are tied to a customer offer. Manager comps, service recovery and employee meals are discretionary — that's where fraud can hide."

### 8 · Where and when discounts concentrate
- Title: **"Two stores and late nights stand out"**
- Visuals: chart **06** (store 84 & store 174 > 4.1% vs 2.04% median) + chart **07** (23:00 → $3.61 per $100 vs $2.08).
- *Say:* "Late at night there are fewer guests and less oversight."

### 9 · Tips
- Title: **"2,756 checks were half-discounted yet tipped 20%+ — 'comp the food, keep the tip'"**
- Visuals: chart **09** (main) + chart **08** (9.1% of card checks tip ≥30%).
- *Say:* "A big discount followed by a big tip can mean the server comped a friend's meal and was paid in tips."

### 10 · Voids and approvals
- Title: **"71% of self-approved discounts happen in one store"**
- Visuals: chart **12** (store 87 472, then store 141 122) + chart **10** ($726K voided).
- *Say:* "This is a process issue, not only individuals: at store 87, the person giving the discount can also approve it."

### 11 · Fair comparison: removing context bias (Sun Holdings' feedback)
- Title: **"63% of the 'top' discounters were just working expensive shifts"**
- Visuals: chart **14** (late shifts 2.59 vs lunch 1.87 per $100) + chart **16** (main). Chart **15** optional (quieter stores discount more: 2.47% vs 1.85%).
- *Say:* "Step 1: we identified the bias — day, daypart and store busyness change discount rates. Step 2: we compared each server with what's **expected for the exact shifts and store they worked** (observed ÷ expected). Of the 145 servers in the raw top 5%, 91 dropped out — and 91 hidden ones appeared."

### 12 · Behavior segments (K-Means)
- Title: **"Four server profiles to monitor"**
- Visual: chart **17** (cluster heatmap). Chart **18** for backup.
- *Say:* "With no fraud labels, we used K-Means — unsupervised learning — to group 2,900 servers by behavior. Red = above average. Profiles overlap, so we use them to describe patterns and the risk score to rank people."

### 13 · Who to audit first
- Title: **"A ranked list of audit leads — not accusations"**
- Visual: chart **20** (top 15, IDs only). Chart **19** optional.
- *Say:* "Two independent signals — Isolation Forest and peer comparison — agree on a small group. Each lead comes with its reasons, so an auditor knows what to check."

### 14 · Built on Databricks
- Screenshots: AI/BI dashboard, a Genie question + answer, Job DAG, lineage graph, `SHOW GRANTS`.
- *Say:* "Business users can explore these results without code, and ask questions in plain English through Genie."
- If screenshots aren't ready: list the tools used (Unity Catalog, Volumes, Auto Loader, Delta, Jobs, AI/BI, Genie, scikit-learn).

### 15 · What's next
- **Proposed risk KPIs:** context-adjusted discount ratio · void rate · self-approval % · "comp & tip" checks · manager concentration · server risk score.
- **Next phases:** automate the Job daily → SQL alerts on the KPIs → AI agent that explains a flagged server to a manager.
- **Questions for Sun Holdings:** confirm discount categories · Check Audit data / confirmed fraud cases to validate · job-role mapping.
- Close by repeating the 4-question story.

### Appendix (backup for questions)
- Chart **13** Benford's Law (with the caveat: menu prices limit the first digits).
- Chart **11** discount vs void scatter · chart **18** cluster map · chart **19** risk scatter · chart **15** store busyness.
- Data-quality full table (from notebook 03).

---

## Who does what (suggestion)
| Person | Slides | Presents |
|---|---|---|
| Ray | 3, 4, 5, 14 (data, pipeline, quality, platform) | technical part |
| Teammate 2 | 1, 2, 6, 7, 8 (problem, baseline, discounts) | opening + business baseline |
| Teammate 3 | 9–13, 15 (tips, voids, bias, ML, next steps) | findings + close |
