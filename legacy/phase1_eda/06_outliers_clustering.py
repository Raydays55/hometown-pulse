# Databricks notebook source
# MAGIC %md
# MAGIC # 06 · Outliers & clustering — who behaves differently?
# MAGIC
# MAGIC Input: `gold_employee_features` (one row per server, only servers with ≥ `MIN_CHECKS_FOR_MODEL` checks).
# MAGIC The table is small (thousands of rows), so we switch to **pandas + scikit-learn** on the driver.
# MAGIC
# MAGIC Three complementary lenses:
# MAGIC
# MAGIC | Method | Question it answers | Why this method |
# MAGIC |---|---|---|
# MAGIC | **Robust z-score vs location peers** (median / MAD) | "Is this server unusual *compared with colleagues in the same restaurant*?" | Controls for location effects (a busy bar vs a quiet store). Median/MAD are not distorted by the very outliers we look for. |
# MAGIC | **Context-adjusted features (O/E)** | "Is it unusual *for the days and shifts they actually worked*?" | Removes day-of-week / daypart / store bias (notebook 04) before any comparison. |
# MAGIC | **Isolation Forest** | "Is this server's *combination* of behaviors rare?" | Unsupervised anomaly detection — we have **no fraud labels**. Isolates points with few random splits. |
# MAGIC | **K-Means** | "What *behavioral profiles* exist among servers?" | Segments servers into groups we can describe and monitor (e.g., "heavy discounters", "high voids + cash"). |
# MAGIC
# MAGIC ⚠️ **An anomaly is not proof of fraud.** The output is a *prioritized list of leads* for a check audit.

# COMMAND ----------

# MAGIC %run ./00_setup

# COMMAND ----------

import numpy as np
import pandas as pd
import matplotlib as mpl
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap

try:
    from sklearn.preprocessing import QuantileTransformer, StandardScaler
    from sklearn.ensemble import IsolationForest
    from sklearn.cluster import KMeans
    from sklearn.decomposition import PCA
    from sklearn.metrics import silhouette_score
except ImportError:
    raise ImportError("scikit-learn missing: run `%pip install scikit-learn` in a cell above, then re-run.")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Features and helper functions

# COMMAND ----------

# Discount/void intensity uses the CONTEXT-ADJUSTED versions (observed ÷ expected for the store/day/daypart mix each
# server actually worked — see notebook 04), so busy-Sunday-dinner servers are not penalized for their schedule.
FEATURES = [
    "risky_discount_oe", "discount_count_oe", "self_approved_rate", "no_manager_rate", "top_manager_share",
    "void_oe", "void_count_oe", "card_tip_rate", "cash_share", "fast_close_rate", "zero_item_check_rate",
    "heavy_discount_tipped_rate", "late_night_discount_rate", "round_amount_rate",
]
# Features where "higher than peers" is the risky direction — used for the peer risk score
PEER_RISK_FEATURES = ["risky_discount_oe", "void_oe", "self_approved_rate", "heavy_discount_tipped_rate", "card_tip_rate"]
RAW_RATES = ["risky_discount_rate", "void_rate", "discounts_per_100_checks", "voids_per_100_checks"]  # kept for reporting
MIN_PEERS = 8          # locations with fewer modeled servers are compared with the whole chain instead
Z_FLAG = 3.0           # robust z above this = "reason" listed for the employee
SEED = 42
K_RANGE = range(3, 8)   # k=2 tends to split only 'has voids' vs 'no voids' — not actionable

# Chart style (same palette as notebook 05)
INK, INK_2, GRID, AXIS, SURFACE = "#0b0b0b", "#52514e", "#e1e0d9", "#c3c2b7", "#fcfcfb"
APPLEBEES_RED, BRAND_BLUE, BRAND_GOLD, LEAF_GREEN = "#C8102E", "#1F6AA5", "#D99A1E", "#4E8A2E"   # Applebee's-inspired
SERIES = [APPLEBEES_RED, BRAND_BLUE, BRAND_GOLD, LEAF_GREEN]
NEUTRAL, CRITICAL = "#c3c2b7", APPLEBEES_RED
# Diverging: blue (below average) ← neutral gray → Applebee's red (above average)
DIVERGING = LinearSegmentedColormap.from_list("div", ["#174E7A", "#6A9CC8", "#F0EFEC", "#E77C8C", "#A30D26"])
mpl.rcParams.update({
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE, "font.size": 11,
    "text.color": INK, "axes.labelcolor": INK_2, "xtick.color": INK_2, "ytick.color": INK_2, "axes.edgecolor": AXIS,
    "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": GRID, "axes.axisbelow": True,
    "legend.frameon": False,
})
if "text.parse_math" in mpl.rcParams:
    mpl.rcParams["text.parse_math"] = False


def add_titles(fig, title, subtitle=None):
    """Title + insight subtitle (auto-wrapped), positioned in inches from the top so they never overlap."""
    import textwrap
    h, w = fig.get_figheight(), fig.get_figwidth()
    fig.suptitle(title, x=0.01, y=1 - 0.2 / h, ha="left", va="top", fontsize=16, fontweight="bold", color=INK)
    lines = textwrap.wrap(subtitle, width=int(w * 11)) if subtitle else []
    if lines:
        fig.text(0.01, 1 - 0.55 / h, "\n".join(lines), ha="left", va="top", fontsize=11.5, color=INK_2, linespacing=1.4)
    fig._content_top = 1 - (0.95 + 0.24 * max(0, len(lines) - 1)) / h


def save_chart(fig, name):
    fig.tight_layout(rect=(0, 0, 1, getattr(fig, "_content_top", 0.9)))
    path = f"{CHARTS_PATH}/{name}.png"
    fig.savefig(path, dpi=200)
    plt.show()
    plt.close(fig)
    print(f"saved → {path}")


def prepare(df):
    """Fill gaps: no discounts/voids = 0; card_tip_rate missing (no card payments) = location median, then chain median."""
    df = df.copy()
    for c in FEATURES:
        df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    loc_med = df.groupby("primary_location_id")["card_tip_rate"].transform("median")
    df["card_tip_rate"] = df["card_tip_rate"].fillna(loc_med).fillna(df["card_tip_rate"].median())
    df[FEATURES] = df[FEATURES].fillna(0.0)
    return df.reset_index(drop=True)


def robust_z(df, cols, group="primary_location_id"):
    """(x - peer median) / (1.4826 × peer MAD); falls back to chain-wide stats for small locations or MAD = 0."""
    out = pd.DataFrame(index=df.index)
    group_size = df.groupby(group)[group].transform("size")
    for c in cols:
        g_med, g_mad = df[c].median(), (df[c] - df[c].median()).abs().median()
        fallback_scale = 1.4826 * g_mad if g_mad > 0 else (df[c].std() or 1.0)
        med = df.groupby(group)[c].transform("median")
        mad = df.groupby(group)[c].transform(lambda s: (s - s.median()).abs().median())
        use_peers = (group_size >= MIN_PEERS) & (mad > 0)
        center = med.where(use_peers, g_med)
        scale = (1.4826 * mad).where(use_peers, fallback_scale)
        out[f"z_{c}"] = ((df[c] - center) / scale).clip(-10, 10)
    return out


def top_reasons(zrow, k=3):
    hits = sorted(((v, c[2:]) for c, v in zrow.items() if v >= Z_FLAG), reverse=True)[:k]
    return ", ".join(f"{name} (z={v:.1f})" for v, name in hits)


def score_employees(feat):
    """Returns the feature table enriched with z-scores, peer score, anomaly score, cluster, PCA coords and risk rank."""
    df = prepare(feat)
    Z = robust_z(df, FEATURES)
    df = pd.concat([df, Z], axis=1)
    df["peer_risk_score"] = Z[[f"z_{c}" for c in PEER_RISK_FEATURES]].clip(lower=0).mean(axis=1)
    df["top_reasons"] = Z.apply(top_reasons, axis=1)

    # Percentile ranks (uniform quantile transform), then standardize: robust to heavy skew, and the many ties at 0
    # ("never voided") get their average percentile instead of an extreme value that would dominate the clusters
    qt = QuantileTransformer(output_distribution="uniform", n_quantiles=min(1000, len(df)), random_state=SEED)
    X = np.clip(StandardScaler().fit_transform(qt.fit_transform(df[FEATURES])), -3, 3)

    # K-Means only on features that vary: if ≥95% of servers share one value (e.g., self-approvals are rare),
    # a handful of servers would form their own cluster. Those features still count in the z-scores and Isolation Forest.
    cluster_feats = [c for c in FEATURES if df[c].value_counts(normalize=True).iloc[0] < 0.95]
    Xc = X[:, [FEATURES.index(c) for c in cluster_feats]]

    iso = IsolationForest(n_estimators=300, contamination="auto", random_state=SEED).fit(X)
    df["anomaly_score"] = -iso.score_samples(X)               # higher = more isolated = more unusual
    df["is_anomaly"] = df["anomaly_score"] >= df["anomaly_score"].quantile(0.98)

    # K-Means: choose k by silhouette (sampled for speed)
    rng = np.random.RandomState(SEED)
    sample = rng.choice(len(Xc), size=min(5000, len(Xc)), replace=False)
    sil = {}
    for k in K_RANGE:
        labels = KMeans(n_clusters=k, n_init=10, random_state=SEED).fit_predict(Xc)
        sil[k] = silhouette_score(Xc[sample], labels[sample])
    best_k = max(sil, key=sil.get)
    km = KMeans(n_clusters=best_k, n_init=20, random_state=SEED).fit(Xc)
    df["cluster"] = km.labels_

    pca = PCA(n_components=2, random_state=SEED).fit(Xc)
    df[["pc1", "pc2"]] = pca.transform(Xc)

    # Combined risk = average percentile rank of the two independent signals
    df["risk_score"] = 0.5 * df["anomaly_score"].rank(pct=True) + 0.5 * df["peer_risk_score"].rank(pct=True)
    df["risk_rank"] = df["risk_score"].rank(ascending=False, method="first").astype(int)

    profile = pd.DataFrame(Xc, columns=cluster_feats).groupby(df["cluster"]).mean()   # mean standardized percentile
    meta = {"silhouette": sil, "best_k": best_k, "pca_var": pca.explained_variance_ratio_, "profile": profile,
            "cluster_features": cluster_feats}
    return df, meta


def cluster_names(profile, n=3, min_lift=0.3):
    """Name each cluster by its most above-average features (what makes the segment stand out)."""
    names = {}
    for c, row in profile.iterrows():
        top = row[row > min_lift].sort_values(ascending=False).index[:n]
        names[c] = " + ".join(f"high {f.replace('_', ' ')}" for f in top) if len(top) else "typical / low activity"
    return names

# COMMAND ----------

# MAGIC %md
# MAGIC ## Chart functions

# COMMAND ----------

def plot_cluster_profiles(profile, sizes, names):
    fig, ax = plt.subplots(figsize=(13, 1.6 + 0.6 * len(profile)))
    add_titles(fig, "Server behavior profiles (K-Means clusters)",
               "Red = above the average server, blue = below (standardized percentile units) · each row is a segment to monitor")
    vmax = max(1.0, float(np.abs(profile.values).max()))
    im = ax.imshow(profile.values, cmap=DIVERGING, vmin=-vmax, vmax=vmax, aspect="auto")
    ax.set_xticks(range(len(profile.columns)), [c.replace("_", " ") for c in profile.columns], rotation=35, ha="right")
    ax.set_yticks(range(len(profile)), [f"Cluster {c} · {sizes[c]:,} servers" for c in profile.index])
    for (i, j), v in np.ndenumerate(profile.values):
        ax.text(j, i, f"{v:+.1f}", ha="center", va="center", fontsize=8.5, color=INK if abs(v) < 0.6 * vmax else SURFACE)
    ax.grid(False)
    cb = fig.colorbar(im, ax=ax, fraction=0.02, pad=0.01)
    cb.outline.set_visible(False)
    return fig


def plot_cluster_map(df, names, pca_var):
    clusters = sorted(df["cluster"].unique())
    ncols = min(3, len(clusters))
    nrows = int(np.ceil(len(clusters) / ncols))
    fig, axes = plt.subplots(nrows, ncols, figsize=(5 * ncols, 4.2 * nrows + 0.9), squeeze=False, sharex=True, sharey=True)
    add_titles(fig, "Behavior map — each panel highlights one cluster",
               f"2D PCA projection of the clustering features ({pca_var.sum():.0%} of variance) · "
               f"gray = all other servers")
    for ax, c in zip(axes.flat, clusters):
        m = df["cluster"] == c
        ax.scatter(df.loc[~m, "pc1"], df.loc[~m, "pc2"], s=8, color=NEUTRAL, alpha=0.5, linewidths=0)
        ax.scatter(df.loc[m, "pc1"], df.loc[m, "pc2"], s=12, color=SERIES[0], alpha=0.8, linewidths=0)
        ax.set_title(f"Cluster {c} · {m.sum():,} servers\n{names[c]}", loc="left", fontsize=10, color=INK)
    for ax in list(axes.flat)[len(clusters):]:
        ax.set_visible(False)
    return fig


def plot_top_risk(df, top_n=15):
    d = df.nsmallest(top_n, "risk_rank").iloc[::-1]
    labels = [f"#{r} · Emp {int(e)} · {loc}" for r, e, loc in
              zip(d["risk_rank"], d["employee_id"], d["primary_location_name"].fillna("?"))]
    fig, ax = plt.subplots(figsize=(14, 0.45 * top_n + 1.8))
    add_titles(fig, f"Top {top_n} servers to audit first (ranked by combined risk)",
               "Bar = how far above same-location peers on risky behaviors (avg. robust z) · text = features ≥ 3 SDs "
               "above peers")
    ax.barh(labels, d["peer_risk_score"], color=CRITICAL, height=0.6)
    xmax = d["peer_risk_score"].max()
    for y, (v, r) in enumerate(zip(d["peer_risk_score"], d["top_reasons"])):
        ax.text(v + 0.02 * xmax, y, r or "rare combination of features (Isolation Forest)", va="center", fontsize=9,
                color=INK_2)
    ax.set_xlim(0, xmax * 2.6)
    ax.set_xlabel("Avg. robust z-score above peers (risky features)")
    ax.grid(axis="y", visible=False)
    return fig


def plot_risk_scatter(df):
    flag = df["risk_rank"] <= max(20, int(0.01 * len(df)))
    fig, ax = plt.subplots(figsize=(12, 6.5))
    add_titles(fig, "Two independent signals agree on a small group",
               f"x = how different from same-location peers · y = how rare the behavior combination is · "
               f"red = top {int(flag.sum())} by combined risk")
    ax.scatter(df.loc[~flag, "peer_risk_score"], df.loc[~flag, "anomaly_score"], s=12, color=NEUTRAL, alpha=0.6,
               linewidths=0, label="Other servers")
    ax.scatter(df.loc[flag, "peer_risk_score"], df.loc[flag, "anomaly_score"], s=30, color=CRITICAL,
               edgecolors=SURFACE, linewidths=0.8, label="Highest combined risk")
    ax.set_xlabel("Peer risk score (mean positive robust z)")
    ax.set_ylabel("Isolation Forest anomaly score")
    ax.legend(loc="lower right")
    return fig

# COMMAND ----------

# MAGIC %md
# MAGIC ## Run the models

# COMMAND ----------

feat = spark.sql(f"SELECT * FROM gold_employee_features WHERE n_checks >= {MIN_CHECKS_FOR_MODEL} AND gross_sales > 0").toPandas()
scored, meta = score_employees(feat)
names = cluster_names(meta["profile"])
print(f"{len(scored):,} servers modeled · silhouette by k: { {k: round(v, 3) for k, v in meta['silhouette'].items()} }")
print(f"chosen k = {meta['best_k']}")
for c, n in names.items():
    print(f"  cluster {c}: {n}")

# COMMAND ----------

sizes = scored["cluster"].value_counts().to_dict()
save_chart(plot_cluster_profiles(meta["profile"], sizes, names), "17_cluster_profiles")
save_chart(plot_cluster_map(scored, names, meta["pca_var"]), "18_cluster_map")
save_chart(plot_risk_scatter(scored), "19_risk_scatter")
save_chart(plot_top_risk(scored), "20_top_risk_servers")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Save scores → `gold_employee_risk_scores` (used by the dashboard and Genie)

# COMMAND ----------

keep = (["employee_id", "primary_location_id", "primary_location_name", "n_checks", "gross_sales", "discount_amt",
         "risky_discount_amt", "void_amt", "tip_amt"] + RAW_RATES + FEATURES + [f"z_{c}" for c in FEATURES] +
        ["peer_risk_score", "anomaly_score", "is_anomaly", "cluster", "risk_score", "risk_rank", "top_reasons"])
out = scored[keep].copy()
out["cluster_name"] = out["cluster"].map(names)
(spark.createDataFrame(out).write.mode("overwrite").option("overwriteSchema", "true")
      .saveAsTable("gold_employee_risk_scores"))
spark.sql("""COMMENT ON TABLE gold_employee_risk_scores IS
  'Per-server fraud-risk screening: robust peer z-scores, Isolation Forest anomaly score, K-Means cluster, combined risk_rank (1 = audit first). Leads, not proof.'""")

display(spark.sql("""
  SELECT risk_rank, employee_id, primary_location_name, n_checks, round(risk_score, 3) AS risk_score,
         round(risky_discount_oe, 2) AS risky_discount_oe, round(void_oe, 2) AS void_oe,
         round(risky_discount_rate, 4) AS risky_discount_rate, round(void_rate, 4) AS void_rate, top_reasons, cluster_name
  FROM gold_employee_risk_scores ORDER BY risk_rank LIMIT 25
"""))
