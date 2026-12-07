# Model challengers: what we tested against production, and why we kept or changed it (Dec 6)

Every stage of Hometown Pulse was re-tested against alternatives suggested by the research. The rules for changing
production were **written down before any test ran** (pre-registration), so a result could not move the goalposts.
Production numbers were reproduced exactly before any challenger was compared. No fraud labels exist, so every test is
either label-free (stability, agreement) or uses the measurable label we already use: "is the server high-risk in the
next 4 weeks?".

**Outcome:** production stays as it is. No challenger beat it by more than chance on the agreed rules. Along the way the
tests produced four findings that make the product easier to trust (below).

## 1 · Detect: are the tiers measuring a habit, or noise?
**Test:** score every server and store twice with the production SQL, once on odd days and once on even days, and
compare. A real habit shows up in both halves.

| Unit | Odd vs even days (rank agreement) | Full-data reliability (Spearman-Brown) | RED in one half → flagged in the other |
|---|---|---|---|
| **Stores** (127) | **0.90** | **0.95** | 12 of 16 RED stores stay RED |
| Servers (2,484) | 0.40 (ratio vs peers) · 0.53 (points per 100) | 0.57 · 0.69 | 47% stay RED or AMBER, vs 12% by chance (4×) |

The server noise sits in low-volume servers: agreement rises from 0.22 (fewest checks) to 0.68 (most checks).

**Store problems are a stable habit.** That is the strongest support for "fix the store control first".

## 2 · Detect: volume-aware limits (funnel plots)
Spiegelhalter's funnel plots compare units of different sizes against limits that widen for small units, with an
overdispersion factor (here φ ≈ 6–9: red-flag points vary 6–9× more than pure chance).
- At the same tier counts, the funnel ranking is more stable: 64% of RED servers stay RED/AMBER in the other half, vs 47%.
- But it would change 27% of today's RED/AMBER servers. The agreed limit was 15%, so **it is not adopted now**: it
  becomes a dashboard chart and a next step with the BI team.
- **Check on today's tiers: 85 of the 88 RED servers sit outside the 95% funnel limit** (beyond what chance explains).
  AMBER is softer: 99 of 243 sit inside it. So RED means "act", AMBER means "watch", which is how the action plan
  already uses them (a REVIEW needs two methods to agree).

## 3 · Prioritize: is the Random Forest the right expected-discount model?
Most checks have a $0 staff discount and a few have a large one. The insurance-claims literature suggests Poisson /
Tweedie losses or a two-part "hurdle" model for such targets. Same training sample, same August test:

| Model | MAE | Poisson deviance | Server rank stability Jul→Aug | Server ranks vs RF |
|---|---|---|---|---|
| **Random Forest (production)** | $1.56 | 4.92 | **0.390** | 1.00 |
| Boosted trees, Poisson | $1.54 | 4.88 | 0.381 | 0.99 |
| Hurdle: P(discount) × amount | **$1.52** | **4.86** | 0.378 | 0.99 |
| Baseline (store × weekday × daypart rate) | $1.68 | 6.03 | 0.451 | 0.93 |

The zero-aware models fit slightly better but rank servers slightly less stably. The agreed rule needed both, so **the
forest stays**. Every tree model ranks servers almost identically (0.99): who gets flagged does not depend on the
algorithm.

**Finding: chain-wide staff discounting is rising.**
- Staff discount per check: May $0.81 · June $0.81 · July $0.89 · August $0.95 (+17%).
- Checks with a staff discount: 5.6% → 6.4%.
- Share of sales: 1.92% → 2.31%.

Models trained on April–July under-predict August by about 16%. So "August only" given ÷ expected ratios are inflated by
about that much for everyone. Ranks don't change, but the size of an August ratio should be read with that in mind.

## 4 · Prioritize: does a generic anomaly detector add anything?
Isolation Forest and a peer-group score (Bolton & Hand: compare each server with the servers whose past behaviour is
most similar) were tested as a fourth method. Both are **clearly worse than the red-flag methods** (the whole 95% range
of the difference is below zero). "Unusual" is not the same as "risky": domain red flags carry the signal.

## 5 · Anticipate: do other algorithms beat the watch list?
Ten methods on the same rows and labels, each trained only on what was known before each cut-off. Four walk-forward
cut-offs pooled (Jun 22 – Jul 20):

| Label | Production | Best challenger | Pooled top-50 precision | Gain, 95% range |
|---|---|---|---|---|
| Red flags rising | Logistic regression, 17.0% | Extra Trees | 20.5% | −2% to +8% |
| Discount above peers | Rule, 15.0% | Extra Trees | 16.0% | −5% to +4% |

Also tested: Random Forest, boosted trees, persistence, three rank-average ensembles, Isolation Forest and peer groups.
For red flags rising, the best challenger technically met the rule as written. But its gain could be zero, and it was
the best of ten (some of the edge is selection luck), so **production stays**. The rule now also requires the gain's
95% range to exclude zero. Every method sits at about 15–20% against a 3–4% base rate (about 5×): the ceiling is the
data, not the algorithm.

## 6 · Act: how sure is the money at stake?
With each repeat rate at the low and high end of its 95% range: **$32.8K at stake in the next 4 weeks (about
$22K–$40K)**. FIX CONTROL $26.9K ($18.4K–$31.3K) · REVIEW $2.9K ($2.1K–$3.9K) · WATCH $3.0K ($1.7K–$4.8K).

## Outside evidence (context, never our own claim)
- **Pierce, Snow & McAfee, "Cleaning House"** (392 restaurants, POS-data monitoring): after monitoring started, theft
  fell about 22% and revenue rose about 7%. It suggests what the pilot could find.
- **Olin Business School study** (83,153 servers, 1,049 restaurants): servers steal less on days when an alert is more
  likely. Detection deters, which supports the daily GM review.
- **Spiegelhalter (2005)**, funnel plots for comparing institutions; **Bolton & Hand (2002)**, statistical fraud
  detection and peer group analysis; ADBench (2022): no single unsupervised detector wins everywhere.

## How to reproduce
The experiment scripts and the pulled data stay local, because the data holds employee IDs (in the team's local experiments folder).
They reuse the repo's own functions (`watch_list.fit_model`, `rows_sql`, `server_flags_sql`, `expected_discount.fit`,
`server_scores`), so a test runs exactly what production runs.
