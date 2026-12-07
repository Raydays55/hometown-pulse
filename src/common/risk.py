"""Server risk scoring for the audit queue (pure pandas / scikit-learn, no Spark).

Three complementary, label-free signals:
1. Robust z-score vs peers in the same store (median / MAD) on context-adjusted features → "unusual vs colleagues".
2. Isolation Forest → "rare combination of behaviors".
3. K-Means → "behavior profile" (describes the style of work, does not rank).

risk_score = average percentile of (1) and (2). These are audit LEADS, not proof of fraud.
"""
import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.ensemble import IsolationForest
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import QuantileTransformer, StandardScaler

# Discount/void intensity uses the CONTEXT-ADJUSTED versions (observed ÷ expected for the store/day/daypart mix each
# server actually worked), so busy-Sunday-dinner servers are not penalized for their schedule.
FEATURES = [
    "risky_discount_oe", "discount_count_oe", "self_approved_rate", "no_manager_rate", "top_manager_share",
    "void_oe", "void_count_oe", "card_tip_rate", "cash_share", "fast_close_rate", "zero_item_check_rate",
    "heavy_discount_tipped_rate", "late_night_discount_rate", "round_amount_rate",
]
# Features where "higher than peers" is the risky direction — used for the peer risk score.
PEER_RISK_FEATURES = ["risky_discount_oe", "void_oe", "self_approved_rate", "heavy_discount_tipped_rate", "card_tip_rate"]
MIN_PEERS = 8           # stores with fewer modeled servers are compared with the whole chain instead
Z_FLAG = 3.0            # a feature ≥ 3 robust SDs above peers becomes a "reason"
SEED = 42
K_RANGE = range(3, 8)   # k=2 tends to split only "has voids" vs "no voids" — not actionable
HIGH_RISK_QUANTILE = 0.98
MEDIUM_RISK_QUANTILE = 0.90

# Plain-English labels for the BI team: (short label for profiles, sentence template for reasons).
# Templates receive the server's value and the chain median.
FEATURE_TEXT = {
    "risky_discount_oe": ("discretionary discounts",
                          lambda v, m: f"discretionary discounts at {v:.1f}x the normal level for their shifts"),
    "discount_count_oe": ("discount frequency",
                          lambda v, m: f"{v:.1f}x as many discounts as expected for their shifts"),
    "void_oe": ("void value", lambda v, m: f"voided value at {v:.1f}x the normal level for their shifts"),
    "void_count_oe": ("void frequency", lambda v, m: f"{v:.1f}x as many voids as expected for their shifts"),
    "self_approved_rate": ("self-approvals",
                           lambda v, m: f"{v:.0%} of their discounts were self-approved (typical: {m:.0%})"),
    "no_manager_rate": ("unapproved discounts",
                        lambda v, m: f"{v:.0%} of their discounts had no manager approval (typical: {m:.0%})"),
    "top_manager_share": ("single-approver reliance",
                          lambda v, m: f"{v:.0%} of their approvals came from one manager (typical: {m:.0%})"),
    "card_tip_rate": ("card tips", lambda v, m: f"card tips average {v:.0%} of the bill (typical: {m:.0%})"),
    "cash_share": ("cash payments", lambda v, m: f"{v:.0%} of their payments were cash (typical: {m:.0%})"),
    "fast_close_rate": ("fast-closed checks",
                        lambda v, m: f"{v:.1%} of checks closed in under 3 minutes (typical: {m:.1%})"),
    "zero_item_check_rate": ("empty checks", lambda v, m: f"{v:.1%} of checks had no items (typical: {m:.1%})"),
    "heavy_discount_tipped_rate": ("comp & tip checks",
                                   lambda v, m: f"{v:.1%} of checks were 50%+ discounted yet tipped (typical: {m:.1%})"),
    "late_night_discount_rate": ("late-night discounts",
                                 lambda v, m: f"{v:.0%} of their discounts were given after 10 pm (typical: {m:.0%})"),
    "round_amount_rate": ("round-amount discounts",
                          lambda v, m: f"{v:.0%} of their discounts were round dollar amounts (typical: {m:.0%})"),
}
UNUSUAL_COMBINATION = "unusual combination of behaviors compared with all servers (Isolation Forest)"


def prepare(df):
    """Fill gaps: no discounts/voids = 0; card_tip_rate missing (no card payments) = store median, then chain median."""
    df = df.copy()
    for c in FEATURES:
        df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    loc_med = df.groupby("primary_location_id")["card_tip_rate"].transform("median")
    df["card_tip_rate"] = df["card_tip_rate"].fillna(loc_med).fillna(df["card_tip_rate"].median())
    df[FEATURES] = df[FEATURES].fillna(0.0)
    return df.reset_index(drop=True)


def robust_z(df, cols, group="primary_location_id"):
    """(x - peer median) / (1.4826 × peer MAD); falls back to chain-wide stats for small stores or MAD = 0."""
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


def reasons_for(values, zrow, medians, k=3):
    """Up to k plain-English reasons: the features that are ≥ Z_FLAG robust SDs above same-store peers."""
    hits = sorted(((z, c[2:]) for c, z in zrow.items() if z >= Z_FLAG), reverse=True)[:k]
    sentences = [FEATURE_TEXT[f][1](values[f], medians[f]) for _, f in hits]
    codes = [f for _, f in hits]
    if not sentences:
        sentences, codes = [UNUSUAL_COMBINATION], ["isolation_forest"]
    text = "; ".join(sentences)
    return text[0].upper() + text[1:], codes


def cluster_names(profile, n=3, min_lift=0.3):
    """Name each K-Means cluster by its most above-average behaviors (what makes the segment stand out)."""
    names = {}
    for c, row in profile.iterrows():
        top = row[row > min_lift].sort_values(ascending=False).index[:n]
        names[c] = ("High " + " + ".join(FEATURE_TEXT[f][0] for f in top)) if len(top) else "Typical / low activity"
    return names


def score_employees(feat):
    """Return (scored DataFrame, meta). One row per server with z-scores, scores, cluster, rank, level and reasons."""
    df = prepare(feat)
    Z = robust_z(df, FEATURES)
    df = pd.concat([df, Z], axis=1)
    df["peer_risk_score"] = Z[[f"z_{c}" for c in PEER_RISK_FEATURES]].clip(lower=0).mean(axis=1)

    # Percentile ranks (uniform quantile transform) then standardize: robust to heavy skew and to the many ties at 0.
    qt = QuantileTransformer(output_distribution="uniform", n_quantiles=min(1000, len(df)), random_state=SEED)
    X = np.clip(StandardScaler().fit_transform(qt.fit_transform(df[FEATURES])), -3, 3)

    # K-Means only on features that vary (if ≥95% of servers share one value, a few servers would form a cluster).
    cluster_feats = [c for c in FEATURES if df[c].value_counts(normalize=True).iloc[0] < 0.95]
    Xc = X[:, [FEATURES.index(c) for c in cluster_feats]]

    # Isolation Forest sees HOW FAR above same-store peers each behavior is (robust z, risky direction only).
    # Percentiles would hide magnitude (4x and 1.2x the norm can share a top percentile), and below-peer behavior
    # (e.g. to-go staff who rarely discount) is not a fraud risk. Every feature is defined so that higher = riskier.
    X_iso = Z.clip(lower=0).values
    iso = IsolationForest(n_estimators=300, contamination="auto", random_state=SEED).fit(X_iso)
    df["anomaly_score"] = -iso.score_samples(X_iso)           # higher = more isolated = more unusual

    rng = np.random.RandomState(SEED)
    sample = rng.choice(len(Xc), size=min(5000, len(Xc)), replace=False)
    k_range = [k for k in K_RANGE if k < len(df)]
    sil = {}
    for k in k_range:
        labels = KMeans(n_clusters=k, n_init=10, random_state=SEED).fit_predict(Xc)
        sil[k] = silhouette_score(Xc[sample], labels[sample])
    best_k = max(sil, key=sil.get)
    km = KMeans(n_clusters=best_k, n_init=20, random_state=SEED).fit(Xc)
    df["cluster"] = km.labels_
    pca = PCA(n_components=2, random_state=SEED).fit(Xc)
    df[["pc1", "pc2"]] = pca.transform(Xc)

    df["risk_score"] = 0.5 * df["anomaly_score"].rank(pct=True) + 0.5 * df["peer_risk_score"].rank(pct=True)
    df["risk_rank"] = df["risk_score"].rank(ascending=False, method="first").astype(int)
    hi, med = df["risk_score"].quantile(HIGH_RISK_QUANTILE), df["risk_score"].quantile(MEDIUM_RISK_QUANTILE)
    df["risk_level"] = np.where(df["risk_score"] >= hi, "HIGH", np.where(df["risk_score"] >= med, "MEDIUM", "LOW"))

    medians = df[FEATURES].median()
    reasons = [reasons_for(df.loc[i, FEATURES], Z.loc[i], medians) for i in df.index]
    df["reasons"] = [r[0] for r in reasons]
    df["reason_codes"] = [r[1] for r in reasons]

    profile = pd.DataFrame(Xc, columns=cluster_feats).groupby(df["cluster"]).mean()
    names = cluster_names(profile)
    df["behavior_profile"] = df["cluster"].map(names)
    meta = {"silhouette": sil, "best_k": best_k, "pca_var": pca.explained_variance_ratio_, "profile": profile,
            "cluster_features": cluster_feats, "cluster_names": names}
    return df, meta
