# Databricks notebook source
# MAGIC %md
# MAGIC # 30 · EDA charts (refreshed from the production pipeline tables)
# MAGIC
# MAGIC Pattern for every chart: **Spark aggregates the big data → a small pandas table → matplotlib draws it → PNG saved to
# MAGIC `/Volumes/workspace/applebees/raw/charts/<schema>/`** (download from Catalog Explorer → Volumes → raw → charts).
# MAGIC
# MAGIC Never `toPandas()` a raw table (millions of rows); always aggregate first.
# MAGIC
# MAGIC Every chart has a **title (what it shows)** and a **subtitle (the insight / the number to remember)**, computed
# MAGIC from the data — rewrite the subtitle in your own words on the slide if needed.

# COMMAND ----------

dbutils.widgets.text("catalog", "workspace")
dbutils.widgets.text("schema", "applebees_prod")
CATALOG = dbutils.widgets.get("catalog")
SCHEMA = dbutils.widgets.get("schema")
spark.sql(f"USE {CATALOG}.{SCHEMA}")

import os
CHARTS_PATH = f"/Volumes/workspace/applebees/raw/charts/{SCHEMA}"   # PNGs for the slides, one folder per schema
os.makedirs(CHARTS_PATH, exist_ok=True)
RISKY_DISCOUNT_CATEGORIES = ("MANAGER_COMP", "SERVICE_RECOVERY", "EMPLOYEE_MEAL")
MIN_CHECKS_FOR_MODEL = 30

# COMMAND ----------

# MAGIC %md
# MAGIC ## Chart helpers (shared style)

# COMMAND ----------

import numpy as np
import pandas as pd
import matplotlib as mpl
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.colors import LinearSegmentedColormap, LogNorm
from matplotlib.ticker import PercentFormatter, FuncFormatter

# Applebee's-inspired palette (brand red + apple-leaf green), validated for colorblind safety in this order.
# Red and green are never adjacent. Categorical slots are used in fixed order; never cycled.
INK, INK_2, MUTED = "#0b0b0b", "#52514e", "#8a8984"
GRID, AXIS, SURFACE = "#e1e0d9", "#c3c2b7", "#fcfcfb"
APPLEBEES_RED, BRAND_BLUE, BRAND_GOLD, LEAF_GREEN = "#C8102E", "#1F6AA5", "#D99A1E", "#4E8A2E"
SERIES = [APPLEBEES_RED, BRAND_BLUE, BRAND_GOLD, LEAF_GREEN]
NEUTRAL = "#c3c2b7"          # de-emphasized marks ("everyone else")
CRITICAL = APPLEBEES_RED     # flagged / outlier — always paired with a text label or legend
SEQ_RAMP = ["#FCE4E7", "#F6BCC4", "#EE8E9C", "#E05A6E", "#C8102E", "#9B0C24", "#66071A"]   # light → dark red
SEQ_CMAP = LinearSegmentedColormap.from_list("applebees_reds", SEQ_RAMP)

CATEGORY_ORDER = ["MANAGER_COMP", "SERVICE_RECOVERY", "EMPLOYEE_MEAL", "PROMO_LOYALTY", "OTHER"]
CATEGORY_COLORS = dict(zip(CATEGORY_ORDER, SERIES[:4] + [NEUTRAL]))

mpl.rcParams.update({
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "font.size": 11, "axes.titlesize": 15, "axes.labelsize": 11,
    "text.color": INK, "axes.labelcolor": INK_2, "xtick.color": INK_2, "ytick.color": INK_2,
    "axes.edgecolor": AXIS, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True,
    "legend.frameon": False,
})
if "text.parse_math" in mpl.rcParams:
    mpl.rcParams["text.parse_math"] = False   # show "$" literally instead of treating "$...$" as math

def add_titles(fig, title, subtitle=None):
    """Title + insight subtitle (auto-wrapped), positioned in inches from the top so they never overlap."""
    import textwrap
    h, w = fig.get_figheight(), fig.get_figwidth()
    fig.suptitle(title, x=0.01, y=1 - 0.2 / h, ha="left", va="top", fontsize=16, fontweight="bold", color=INK)
    lines = textwrap.wrap(subtitle, width=int(w * 11)) if subtitle else []
    if lines:
        fig.text(0.01, 1 - 0.55 / h, "\n".join(lines), ha="left", va="top", fontsize=11.5, color=INK_2, linespacing=1.4)
    fig._content_top = 1 - (0.95 + 0.24 * max(0, len(lines) - 1)) / h

def new_chart(title, subtitle=None, figsize=(12, 6.5), **subplot_kw):
    fig, ax = plt.subplots(figsize=figsize, **subplot_kw)
    add_titles(fig, title, subtitle)
    return fig, ax

def save_chart(fig, name):
    fig.tight_layout(rect=(0, 0, 1, getattr(fig, "_content_top", 0.9)))
    path = f"{CHARTS_PATH}/{name}.png"
    fig.savefig(path, dpi=200)
    plt.show()
    plt.close(fig)
    print(f"saved → {path}")

money = FuncFormatter(lambda v, _: f"${v/1e6:.1f}M" if abs(v) >= 1e6 else (f"${v/1e3:.0f}K" if abs(v) >= 1e3 else f"${v:.0f}"))
pct = PercentFormatter(xmax=1, decimals=0)

def fmt_money(v):
    return money(v, None)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Plot functions (each takes a small pandas DataFrame)

# COMMAND ----------

def plot_coverage(df):
    """df: location_id, business_date, n_checks"""
    pv = df.pivot_table(index="location_id", columns="business_date", values="n_checks", fill_value=0)
    pv = pv.loc[pv.sum(axis=1).sort_values(ascending=False).index]
    missing = int((pv == 0).sum().sum())
    fig, ax = new_chart("Data coverage — checks per location per day",
                        f"{pv.shape[0]} locations × {pv.shape[1]} days · {missing:,} location-days with no checks (white cells)")
    data = np.ma.masked_equal(pv.values, 0)
    im = ax.imshow(data, aspect="auto", cmap=SEQ_CMAP, interpolation="nearest")
    dates = pd.to_datetime(pv.columns)
    ticks = [i for i, d in enumerate(dates) if d.day == 1]
    ax.set_xticks(ticks, [dates[i].strftime("%b %d") for i in ticks])
    ax.set_yticks([])
    ax.set_ylabel("Locations (sorted by volume)")
    ax.grid(False)
    cb = fig.colorbar(im, ax=ax, fraction=0.025, pad=0.01)
    cb.set_label("Checks per day", color=INK_2)
    cb.outline.set_visible(False)
    return fig


def plot_daily_sales(df):
    """df: business_date, net_sales"""
    df = df.sort_values("business_date").copy()
    df["business_date"] = pd.to_datetime(df["business_date"])
    df["avg7"] = df["net_sales"].rolling(7, min_periods=1).mean()
    peak = df.loc[df["net_sales"].idxmax()]
    fig, ax = new_chart("Daily net sales — all locations",
                        f"Avg ${df['net_sales'].mean()/1e3:,.0f}K/day · peak {peak['business_date']:%a %b %d} "
                        f"({fmt_money(peak['net_sales'])}) · clear weekly cycle")
    ax.plot(df["business_date"], df["net_sales"], color=NEUTRAL, lw=1.5, label="Daily")
    ax.plot(df["business_date"], df["avg7"], color=SERIES[0], lw=2.5, label="7-day average")
    ax.yaxis.set_major_formatter(money)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    ax.set_ylim(bottom=0)
    ax.legend(loc="lower right")
    ax.grid(axis="x", visible=False)
    return fig


def plot_dow_hour(df):
    """df: day_of_week (1=Sun), open_hour, avg_checks"""
    order = [2, 3, 4, 5, 6, 7, 1]
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    pv = df.pivot_table(index="day_of_week", columns="open_hour", values="avg_checks", fill_value=0).reindex(order).fillna(0)
    hours = [h for h in range(24) if h in pv.columns and pv[h].sum() > 0]
    hours = sorted(hours, key=lambda h: (h - 6) % 24)   # business day starts ~6am
    pv = pv[hours]
    peak_d, peak_h = np.unravel_index(np.argmax(pv.values), pv.shape)
    fig, ax = new_chart("When guests come — average checks opened per hour",
                        f"Peak: {names[peak_d]} {hours[peak_h]:02d}:00 · dinner (5–8 pm) and weekends drive volume",
                        figsize=(12, 5))
    im = ax.imshow(pv.values, aspect="auto", cmap=SEQ_CMAP)
    ax.set_yticks(range(7), names)
    ax.set_xticks(range(len(hours)), [f"{h:02d}" for h in hours])
    ax.set_xlabel("Hour the check was opened")
    ax.grid(False)
    cb = fig.colorbar(im, ax=ax, fraction=0.025, pad=0.01)
    cb.outline.set_visible(False)
    return fig


def plot_mix(channel_df, pay_df):
    """channel_df: channel, net_sales · pay_df: payment_group, amount"""
    fig, axes = plt.subplots(1, 2, figsize=(13, 5.5))
    for ax, d, label_col, val_col, title in [
        (axes[0], channel_df, "channel", "net_sales", "Net sales by channel"),
        (axes[1], pay_df, "payment_group", "amount", "Payments by method"),
    ]:
        d = d.sort_values(val_col)
        share = d[val_col] / d[val_col].sum()
        ax.barh(d[label_col], share, color=SERIES[0], height=0.6)
        for y, s, v in zip(range(len(d)), share, d[val_col]):
            ax.text(s + 0.01, y, f"{s:.0%}  ({fmt_money(v)})", va="center", color=INK_2, fontsize=10)
        ax.set_title(title, loc="left", fontsize=12, color=INK)
        ax.xaxis.set_major_formatter(pct)
        ax.set_xlim(0, min(1.0, share.max() + 0.3))
        ax.grid(axis="y", visible=False)
    top_ch = channel_df.sort_values("net_sales").iloc[-1]
    add_titles(fig, "Sales mix — channel and payment method",
               f"{top_ch['channel']} is {top_ch['net_sales']/channel_df['net_sales'].sum():.0%} of net sales; "
               f"cash payments are where discount/void fraud is hardest to trace")
    return fig


def plot_discount_pareto(cat_df, name_df, top_n=15):
    """cat_df: discount_category, discount_amt · name_df: discount_name, discount_category, discount_amt"""
    total = cat_df["discount_amt"].sum()
    risky = cat_df[cat_df["discount_category"].isin(RISKY_DISCOUNT_CATEGORIES)]["discount_amt"].sum()
    fig, axes = plt.subplots(1, 2, figsize=(14, 6.5), gridspec_kw={"width_ratios": [1, 1.6]})
    add_titles(fig, "Where the discount dollars go",
               f"{fmt_money(total)} discounted in total · {risky/total:.0%} is discretionary "
               f"(manager comps, service recovery, employee meals) — the fraud-relevant part")
    # left: by category
    c = cat_df.set_index("discount_category").reindex(CATEGORY_ORDER).dropna().iloc[::-1]
    axes[0].barh(c.index, c["discount_amt"], color=[CATEGORY_COLORS[k] for k in c.index], height=0.6)
    for y, v in enumerate(c["discount_amt"]):
        axes[0].text(v, y, f"  {v/total:.0%}", va="center", color=INK_2)
    axes[0].set_title("By category", loc="left", fontsize=12)
    axes[0].xaxis.set_major_formatter(money)
    axes[0].grid(axis="y", visible=False)
    # right: top discount names with cumulative share as text (no dual axis)
    n = name_df.groupby(["discount_name", "discount_category"], as_index=False)["discount_amt"].sum()
    n = n.sort_values("discount_amt", ascending=False).head(top_n)
    n["cum_share"] = n["discount_amt"].cumsum() / total
    n = n.iloc[::-1]
    axes[1].barh(n["discount_name"], n["discount_amt"], color=[CATEGORY_COLORS.get(k, NEUTRAL) for k in n["discount_category"]], height=0.7)
    for y, (v, cs) in enumerate(zip(n["discount_amt"], n["cum_share"])):
        axes[1].text(v, y, f"  {fmt_money(v)} · cum {cs:.0%}", va="center", color=INK_2, fontsize=9.5)
    axes[1].set_title(f"Top {top_n} discount names", loc="left", fontsize=12)
    axes[1].xaxis.set_major_formatter(money)
    axes[1].set_xlim(0, n["discount_amt"].max() * 1.35)
    axes[1].grid(axis="y", visible=False)
    handles = [mpl.patches.Patch(color=CATEGORY_COLORS[k], label=k.replace("_", " ").title()) for k in CATEGORY_ORDER]
    axes[1].legend(handles=handles, loc="lower right", fontsize=9.5)
    return fig


def plot_location_discount_rate(df, label_top=5):
    """df: location_name, discount_rate (risky discount $ / gross $)"""
    d = df.sort_values("discount_rate", ascending=False).reset_index(drop=True)
    q1, q3 = d["discount_rate"].quantile([0.25, 0.75])
    cutoff = q3 + 1.5 * (q3 - q1)
    med = d["discount_rate"].median()
    out = d["discount_rate"] > cutoff
    fig, ax = new_chart("Discretionary discount rate by location",
                        f"Median {med:.2%} of gross sales · {int(out.sum())} locations above the outlier cutoff "
                        f"(Q3 + 1.5×IQR = {cutoff:.2%})", figsize=(13, 6))
    ax.bar(range(len(d)), d["discount_rate"], color=np.where(out, CRITICAL, NEUTRAL), width=0.8)
    ax.axhline(med, color=INK_2, lw=1, ls="--")
    ax.text(len(d) - 1, med, "median", ha="right", va="bottom", color=INK_2, fontsize=9.5)
    for i in range(min(label_top, int(out.sum()))):
        ax.text(i, d.loc[i, "discount_rate"], f" {d.loc[i, 'location_name']}", rotation=60, ha="left", va="bottom",
                fontsize=9, color=INK)
    ax.set_xticks([])
    ax.set_xlabel(f"{len(d)} locations, ranked")
    ax.yaxis.set_major_formatter(PercentFormatter(xmax=1, decimals=1))
    ax.set_ylim(0, d["discount_rate"].max() * 1.25)
    ax.legend(handles=[mpl.patches.Patch(color=CRITICAL, label="Outlier location"),
                       mpl.patches.Patch(color=NEUTRAL, label="Within normal range")], loc="upper right")
    ax.grid(axis="x", visible=False)
    return fig


def plot_discount_by_hour(df):
    """df: open_hour, risky_discount_amt, gross_sales"""
    d = df[df["gross_sales"] > 0].copy()
    d = d[d["gross_sales"] >= 0.005 * d["gross_sales"].sum()]   # hours with ≥0.5% of sales (a few 5–7 am checks are noise)
    d["rate"] = d["risky_discount_amt"] / d["gross_sales"]
    d["order"] = (d["open_hour"] - 6) % 24
    d = d.sort_values("order")
    base = (d["risky_discount_amt"].sum() / d["gross_sales"].sum())
    worst = d.loc[d["rate"].idxmax()]
    fig, ax = new_chart("Discretionary discounts per $100 of sales, by hour",
                        f"Overall {base*100:.2f} per $100 · highest at {int(worst['open_hour']):02d}:00 "
                        f"({worst['rate']*100:.2f} per $100) — hours with ≥0.5% of sales only")
    ax.bar([f"{h:02d}" for h in d["open_hour"]], d["rate"] * 100, color=SERIES[0], width=0.7)
    ax.axhline(base * 100, color=INK_2, lw=1, ls="--")
    ax.set_xlabel("Hour the check was opened")
    ax.set_ylabel("$ discounted per $100 gross")
    ax.grid(axis="x", visible=False)
    return fig


def plot_tip_distribution(df):
    """df: tip_bin (0..60, % of pre-tip amount), n_checks — card-paid checks"""
    d = df.sort_values("tip_bin")
    total = d["n_checks"].sum()
    over30 = d[d["tip_bin"] >= 30]["n_checks"].sum()
    zero = d[d["tip_bin"] == 0]["n_checks"].sum()
    fig, ax = new_chart("Tip as % of the bill — card payments",
                        f"{zero/total:.0%} of card checks have no tip · {over30/total:.1%} tip 30%+ "
                        f"({over30:,} checks) — the tail to audit for inflated tips")
    ax.bar(d["tip_bin"], d["n_checks"], color=np.where(d["tip_bin"] >= 30, CRITICAL, NEUTRAL), width=0.9)
    ax.set_xlabel("Tip % of pre-tip amount (60 = 60% or more)")
    ax.set_ylabel("Checks")
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax.legend(handles=[mpl.patches.Patch(color=CRITICAL, label="Tip ≥ 30%"),
                       mpl.patches.Patch(color=NEUTRAL, label="Tip < 30%")])
    ax.grid(axis="x", visible=False)
    return fig


def plot_comp_and_tip(df):
    """df: disc_bin (0..1 step .05), tip_bin (0..0.5 step .025), n_checks — checks with gross > 0"""
    d = df.assign(disc_bin=df["disc_bin"].astype(float).round(3), tip_bin=df["tip_bin"].astype(float).round(3))
    pv = (d.pivot_table(index="tip_bin", columns="disc_bin", values="n_checks", aggfunc="sum", fill_value=0)
            .reindex(index=np.round(np.arange(0, 0.5001, 0.025), 3), columns=np.round(np.arange(0, 1.0001, 0.05), 3),
                     fill_value=0))
    sus = df[(df["disc_bin"] >= 0.5) & (df["tip_bin"] >= 0.2)]["n_checks"].sum()
    fig, ax = new_chart("Comp the food, keep the tip? — discount vs tip per check",
                        f"{sus:,} checks were ≥50% discounted yet tipped ≥20% of the gross bill (dashed box) — "
                        f"each one is a candidate for check audit")
    im = ax.imshow(pv.values + 0.0, origin="lower", aspect="auto", cmap=SEQ_CMAP,
                   norm=LogNorm(vmin=1, vmax=max(2, pv.values.max())),
                   extent=[0, 1.05, 0, 0.525])
    ax.add_patch(mpl.patches.Rectangle((0.5, 0.2), 0.55, 0.325, fill=False, ec=CRITICAL, lw=2, ls="--"))
    ax.text(0.52, 0.49, "Suspicious zone", color=CRITICAL, fontsize=10, va="top")
    ax.xaxis.set_major_formatter(pct)
    ax.yaxis.set_major_formatter(pct)
    ax.set_xlabel("Discount as % of gross bill")
    ax.set_ylabel("Tip as % of gross bill")
    ax.grid(False)
    cb = fig.colorbar(im, ax=ax, fraction=0.025, pad=0.01)
    cb.set_label("Checks (log scale)", color=INK_2)
    cb.ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
    cb.outline.set_visible(False)
    return fig


def plot_void_reasons(df):
    """df: void_reason, n_voids, void_amt"""
    d = df.sort_values("void_amt")
    total = d["void_amt"].sum()
    fig, ax = new_chart("Voids by reason",
                        f"{fmt_money(total)} voided across {d['n_voids'].sum():,} items · "
                        f"'{d.iloc[-1]['void_reason']}' is the top reason — vague reasons ('OTHER') deserve scrutiny")
    ax.barh(d["void_reason"], d["void_amt"], color=SERIES[0], height=0.6)
    for y, (v, n) in enumerate(zip(d["void_amt"], d["n_voids"])):
        ax.text(v, y, f"  {fmt_money(v)} · {n:,} voids", va="center", color=INK_2, fontsize=10)
    ax.xaxis.set_major_formatter(money)
    ax.set_xlim(0, d["void_amt"].max() * 1.3)
    ax.grid(axis="y", visible=False)
    return fig


def plot_employee_scatter(df):
    """df: employee_id, risky_discount_rate, void_rate, gross_sales (employees with enough checks)"""
    d = df.copy()
    xq, yq = d["risky_discount_rate"].quantile(0.99), d["void_rate"].quantile(0.99)
    d["flag"] = (d["risky_discount_rate"] > xq) | (d["void_rate"] > yq)
    size = 10 + 140 * (d["gross_sales"] / d["gross_sales"].max())
    fig, ax = new_chart("Employee behavior — discretionary discounts vs voids",
                        f"{len(d):,} servers with ≥{MIN_CHECKS_FOR_MODEL} checks · {int(d['flag'].sum())} are in the top 1% "
                        f"on either axis (red) · bubble size = sales handled")
    ax.scatter(d.loc[~d.flag, "risky_discount_rate"], d.loc[~d.flag, "void_rate"], s=size[~d.flag], color=NEUTRAL,
               alpha=0.55, edgecolors=SURFACE, linewidths=0.6, label="Other servers")
    ax.scatter(d.loc[d.flag, "risky_discount_rate"], d.loc[d.flag, "void_rate"], s=size[d.flag], color=CRITICAL,
               alpha=0.9, edgecolors=SURFACE, linewidths=0.8, label="Top 1% (discount or void rate)")
    ax.axvline(xq, color=INK_2, lw=0.8, ls="--")
    ax.axhline(yq, color=INK_2, lw=0.8, ls="--")
    ax.xaxis.set_major_formatter(PercentFormatter(xmax=1, decimals=1))
    ax.yaxis.set_major_formatter(PercentFormatter(xmax=1, decimals=1))
    ax.set_xlim(0, d["risky_discount_rate"].quantile(0.999) * 1.1)
    ax.set_ylim(0, d["void_rate"].quantile(0.999) * 1.1)
    ax.set_xlabel("Discretionary discount $ / gross sales handled")
    ax.set_ylabel("Void $ / gross sales handled")
    ax.legend(loc="upper right")
    return fig


def plot_self_approvals(df, top_n=15):
    """df: location_name, n_self_approved, n_discounts"""
    d = df[df["n_self_approved"] > 0].sort_values("n_self_approved", ascending=False).head(top_n).iloc[::-1]
    total = df["n_self_approved"].sum()
    fig, ax = new_chart("Self-approved discounts (employee = approving manager)",
                        f"{total:,} discounts were approved by the same person who applied them — "
                        f"top {len(d)} locations shown", figsize=(12, 6))
    ax.barh(d["location_name"], d["n_self_approved"], color=SERIES[0], height=0.6)
    for y, (v, n) in enumerate(zip(d["n_self_approved"], d["n_discounts"])):
        ax.text(v, y, f"  {v:,} ({v/n:.1%} of the location's discounts)", va="center", color=INK_2, fontsize=10)
    ax.set_xlim(0, d["n_self_approved"].max() * 1.45)
    ax.grid(axis="y", visible=False)
    return fig


BENFORD = {d: np.log10(1 + 1 / d) for d in range(1, 10)}

def digit_shares(df):
    obs = df.set_index("first_digit")["n"].reindex(range(1, 10), fill_value=0)
    return obs / obs.sum()

def benford_mad(df, expected=None):
    """df: first_digit, n → mean absolute deviation vs Benford (or vs another expected distribution)"""
    obs = digit_shares(df)
    expected = expected if expected is not None else BENFORD
    return float(np.mean([abs(obs[d] - expected[d]) for d in range(1, 10)]))

def plot_benford(df):
    """df: first_digit, n (discretionary discount amounts)"""
    obs = df.set_index("first_digit")["n"].reindex(range(1, 10), fill_value=0)
    share = obs / obs.sum()
    mad = benford_mad(df)
    verdict = ("close conformity" if mad < 0.006 else "acceptable conformity" if mad < 0.012
               else "marginal conformity" if mad < 0.015 else "NON-conformity")
    fig, ax = new_chart("Benford's Law — first digit of discretionary discount amounts",
                        f"MAD = {mad:.4f} → {verdict} (Nigrini). Caveat: comps are capped by menu prices ($10–19 items), "
                        f"so the chain's own digit profile is the baseline for comparing locations/employees")
    digits = list(range(1, 10))
    ax.bar(digits, share.values, color=SERIES[0], width=0.6, label="Observed")
    ax.plot(digits, [BENFORD[d] for d in digits], color=INK, lw=2, marker="o", ms=8,
            markeredgecolor=SURFACE, markeredgewidth=2, label="Benford expected")
    for d in digits:
        ax.text(d, share[d] + 0.006, f"{share[d]:.1%}", ha="center", color=INK_2, fontsize=9.5)
    ax.set_xticks(digits)
    ax.set_xlabel("First digit of the amount")
    ax.yaxis.set_major_formatter(pct)
    ax.legend()
    ax.grid(axis="x", visible=False)
    return fig


DAYPART_ORDER = ["LUNCH", "AFTERNOON", "DINNER", "LATE"]
DOW_ORDER = [(2, "Mon"), (3, "Tue"), (4, "Wed"), (5, "Thu"), (6, "Fri"), (7, "Sat"), (1, "Sun")]

def plot_bias_dow_daypart(df):
    """df: day_of_week (1=Sun), daypart, risky_discount_amt, gross_sales — chain-wide"""
    d = df.groupby(["day_of_week", "daypart"], as_index=False)[["risky_discount_amt", "gross_sales"]].sum()
    d["rate"] = 100 * d["risky_discount_amt"] / d["gross_sales"]
    pv = d.pivot(index="day_of_week", columns="daypart", values="rate").reindex(
        index=[k for k, _ in DOW_ORDER], columns=DAYPART_ORDER)
    hi = np.unravel_index(np.nanargmax(pv.values), pv.shape)
    lo = np.unravel_index(np.nanargmin(pv.values), pv.shape)
    ratio = pv.values[hi] / pv.values[lo]
    fig, ax = new_chart("Context bias #1 — discretionary discounts depend on WHEN a server works",
                        f"$ discounted per $100 of sales · highest: {DOW_ORDER[hi[0]][1]} {DAYPART_ORDER[hi[1]].lower()} "
                        f"({pv.values[hi]:.2f}) vs lowest: {DOW_ORDER[lo[0]][1]} {DAYPART_ORDER[lo[1]].lower()} "
                        f"({pv.values[lo]:.2f}) → {ratio:.1f}× · raw rates penalize servers on 'expensive' shifts",
                        figsize=(11, 6))
    im = ax.imshow(pv.values, cmap=SEQ_CMAP, aspect="auto")
    ax.set_yticks(range(7), [n for _, n in DOW_ORDER])
    ax.set_xticks(range(4), [p.title() for p in DAYPART_ORDER])
    vmax = np.nanmax(pv.values)
    for (i, j), v in np.ndenumerate(pv.values):
        if not np.isnan(v):
            ax.text(j, i, f"{v:.2f}", ha="center", va="center", fontsize=10.5,
                    color=SURFACE if v > 0.65 * vmax else INK)
    ax.grid(False)
    cb = fig.colorbar(im, ax=ax, fraction=0.03, pad=0.01)
    cb.set_label("$ per $100 gross", color=INK_2)
    cb.outline.set_visible(False)
    return fig


def plot_bias_busyness(df):
    """df: busyness_quartile (1-4), avg_checks_per_day, risky_discount_rate, void_rate — one row per location"""
    g = df.groupby("busyness_quartile").agg(
        lo=("avg_checks_per_day", "min"), hi=("avg_checks_per_day", "max"),
        disc=("risky_discount_rate", "median"), void=("void_rate", "median"), n=("avg_checks_per_day", "size")).reset_index()
    labels = [f"Q{int(q)}\n{lo:.0f}–{hi:.0f}/day" for q, lo, hi in zip(g["busyness_quartile"], g["lo"], g["hi"])]
    fig, axes = plt.subplots(1, 2, figsize=(13, 5.8))
    add_titles(fig, "Context bias #2 — rates differ by how busy the store is",
               f"Median location in each busyness quartile (Q1 = quietest, Q4 = busiest; {int(g['n'].iloc[0])} stores each) · "
               f"this is why every server is compared against their own store and shifts")
    for ax, col, title in [(axes[0], "disc", "Discretionary discount rate"), (axes[1], "void", "Void rate")]:
        ax.bar(labels, g[col], color=SERIES[0], width=0.6)
        for x, v in enumerate(g[col]):
            ax.text(x, v, f"{v:.2%}", ha="center", va="bottom", fontsize=10, color=INK_2)
        ax.set_title(title, loc="left", fontsize=12)
        ax.set_xlabel("Store busyness quartile (avg checks per day)")
        ax.yaxis.set_major_formatter(PercentFormatter(xmax=1, decimals=1))
        ax.set_ylim(0, g[col].max() * 1.2)
        ax.grid(axis="x", visible=False)
    return fig


def plot_raw_vs_adjusted(df, top_share=0.05):
    """df: employee_id, risky_discount_rate (raw), risky_discount_oe (context-adjusted) — servers with enough checks"""
    d = df.copy()
    d["raw_pct"] = d["risky_discount_rate"].rank(pct=True)
    d["adj_pct"] = d["risky_discount_oe"].rank(pct=True)
    cut = 1 - top_share
    both = (d.raw_pct > cut) & (d.adj_pct > cut)
    only_raw = (d.raw_pct > cut) & ~both
    only_adj = (d.adj_pct > cut) & ~both
    rest = ~(both | only_raw | only_adj)
    n_top = int((d.raw_pct > cut).sum())
    fig, ax = new_chart("Adjusting for context changes who looks suspicious",
                        f"Top {top_share:.0%} by raw discount rate = {n_top} servers · {int(only_raw.sum())} of them fall out "
                        f"after adjusting for store/day/daypart, {int(only_adj.sum())} new ones appear · "
                        f"{int(both.sum())} are high either way", figsize=(11, 7))
    ax.scatter(d.loc[rest, "raw_pct"], d.loc[rest, "adj_pct"], s=10, color=NEUTRAL, alpha=0.5, linewidths=0,
               label="Other servers")
    ax.scatter(d.loc[only_raw, "raw_pct"], d.loc[only_raw, "adj_pct"], s=26, color=BRAND_GOLD, linewidths=0,
               label="High only on raw rate (explained by their shifts)")
    ax.scatter(d.loc[only_adj, "raw_pct"], d.loc[only_adj, "adj_pct"], s=26, color=BRAND_BLUE, linewidths=0,
               label="High only after adjusting (hidden by their shifts)")
    ax.scatter(d.loc[both, "raw_pct"], d.loc[both, "adj_pct"], s=34, color=CRITICAL, edgecolors=SURFACE,
               linewidths=0.8, label="High either way")
    ax.axvline(cut, color=INK_2, lw=0.8, ls="--")
    ax.axhline(cut, color=INK_2, lw=0.8, ls="--")
    ax.xaxis.set_major_formatter(pct)
    ax.yaxis.set_major_formatter(pct)
    ax.set_xlabel("Percentile — raw discretionary discount rate")
    ax.set_ylabel("Percentile — context-adjusted (observed / expected)")
    ax.legend(loc="lower right", fontsize=9.5)
    return fig

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1 · Data overview

# COMMAND ----------

cov = spark.sql("SELECT location_id, business_date, count(*) AS n_checks FROM st_checks_cleaned GROUP BY ALL").toPandas()
save_chart(plot_coverage(cov), "01_data_coverage")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2 · Business baseline

# COMMAND ----------

daily = spark.sql("SELECT business_date, sum(net_sales) AS net_sales FROM st_checks_cleaned GROUP BY ALL").toPandas()
save_chart(plot_daily_sales(daily), "02_daily_sales")

dow = spark.sql("""
  SELECT day_of_week, open_hour, count(*) / count(DISTINCT business_date) AS avg_checks
  FROM st_checks_cleaned WHERE open_hour IS NOT NULL GROUP BY ALL
""").toPandas()
save_chart(plot_dow_hour(dow), "03_dow_hour_heatmap")

channel = spark.sql("""
  SELECT coalesce(r.channel, 'UNKNOWN') AS channel, sum(c.net_sales) AS net_sales
  FROM st_checks_cleaned c LEFT JOIN mv_dim_revenue_center r USING (revenue_center_id) GROUP BY ALL
""").toPandas()
pay = spark.sql("SELECT payment_group, sum(amount_ex_tip) AS amount FROM st_payments GROUP BY ALL").toPandas()
save_chart(plot_mix(channel, pay), "04_sales_mix")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3 · Discounts

# COMMAND ----------

cat = spark.sql("SELECT discount_category, sum(discount_amt) AS discount_amt FROM st_discounts GROUP BY ALL").toPandas()
names = spark.sql("""
  SELECT upper(trim(discount_name)) AS discount_name, discount_category, sum(discount_amt) AS discount_amt
  FROM st_discounts GROUP BY ALL
""").toPandas()
save_chart(plot_discount_pareto(cat, names), "05_discount_pareto")

risky_list = ", ".join(f"'{c}'" for c in RISKY_DISCOUNT_CATEGORIES)
loc_rate = spark.sql(f"""
  WITH g AS (SELECT location_id, sum(gross_sales) AS gross FROM st_checks_cleaned GROUP BY ALL),
       d AS (SELECT location_id, sum(discount_amt) AS disc FROM st_discounts
             WHERE discount_category IN ({risky_list}) GROUP BY ALL)
  SELECT coalesce(l.location_name, CAST(g.location_id AS STRING)) AS location_name,
         coalesce(d.disc, 0) / g.gross AS discount_rate
  FROM g LEFT JOIN d USING (location_id) LEFT JOIN mv_dim_location l USING (location_id)
  WHERE g.gross > 0
""").toPandas()
save_chart(plot_location_discount_rate(loc_rate), "06_location_discount_rate")

by_hour = spark.sql(f"""
  WITH g AS (SELECT open_hour, sum(gross_sales) AS gross_sales FROM st_checks_cleaned GROUP BY ALL),
       d AS (SELECT open_hour, sum(discount_amt) AS risky_discount_amt FROM st_discounts
             WHERE discount_category IN ({risky_list}) GROUP BY ALL)
  SELECT g.open_hour, coalesce(d.risky_discount_amt, 0) AS risky_discount_amt, g.gross_sales
  FROM g LEFT JOIN d USING (open_hour) WHERE g.open_hour IS NOT NULL AND g.gross_sales > 1000
""").toPandas()
save_chart(plot_discount_by_hour(by_hour), "07_discount_by_hour")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4 · Tips

# COMMAND ----------

tips = spark.sql("""
  WITH card AS (
    SELECT check_key, sum(tip_amt) AS tip, sum(amount_ex_tip) AS base
    FROM st_payments WHERE payment_group IN ('CARD', 'ONLINE_CARD') GROUP BY check_key
  )
  SELECT least(60, floor(100 * tip / base)) AS tip_bin, count(*) AS n_checks
  FROM card WHERE base > 0 AND tip >= 0 GROUP BY ALL
""").toPandas()
save_chart(plot_tip_distribution(tips), "08_tip_distribution")

comp_tip = spark.sql("""
  SELECT least(1.0D, floor(total_discount_amt / gross_sales / 0.05D) * 0.05D)  AS disc_bin,   -- D = DOUBLE literal
         least(0.5D, floor(tip_amt / gross_sales / 0.025D) * 0.025D)         AS tip_bin,
         count(*) AS n_checks
  FROM st_checks_cleaned WHERE gross_sales > 0 AND tip_amt >= 0 AND total_discount_amt >= 0
  GROUP BY ALL
""").toPandas()
save_chart(plot_comp_and_tip(comp_tip), "09_comp_and_keep_tip")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 5 · Voids

# COMMAND ----------

voids = spark.sql("SELECT void_reason, count(*) AS n_voids, sum(void_amt) AS void_amt FROM st_voids GROUP BY ALL").toPandas()
save_chart(plot_void_reasons(voids), "10_void_reasons")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 6 · Employee behavior

# COMMAND ----------

emp = spark.sql(f"""
  SELECT employee_id, risky_discount_rate, void_rate, gross_sales
  FROM mv_employee_features WHERE n_checks >= {MIN_CHECKS_FOR_MODEL} AND gross_sales > 0
""").toPandas()
save_chart(plot_employee_scatter(emp), "11_employee_discount_vs_void")

self_ap = spark.sql("""
  SELECT coalesce(l.location_name, CAST(d.location_id AS STRING)) AS location_name,
         sum(CASE WHEN is_self_approved THEN 1 ELSE 0 END) AS n_self_approved, count(*) AS n_discounts
  FROM st_discounts d LEFT JOIN mv_dim_location l USING (location_id) GROUP BY ALL
""").toPandas()
save_chart(plot_self_approvals(self_ap), "12_self_approvals")

benford = spark.sql(f"""
  SELECT CAST(substr(regexp_replace(CAST(CAST(discount_amt AS DECIMAL(12, 2)) AS STRING), '[^1-9]', ''), 1, 1) AS INT) AS first_digit,
         count(*) AS n
  FROM st_discounts
  WHERE discount_category IN ('MANAGER_COMP', 'SERVICE_RECOVERY') AND discount_amt >= 1
  GROUP BY ALL
""").toPandas().dropna()
save_chart(plot_benford(benford), "13_benford_discounts")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 7 · Context bias — identify it first, then adjust for it
# MAGIC Sun Holdings' point: a server on busy Sunday dinners at a crowded store naturally gives more discounts than one on
# MAGIC quiet Tuesday lunches. Charts 14–15 **show** the bias; chart 16 shows **how much the ranking changes** once we use
# MAGIC observed ÷ expected (O/E) for each server's exact store/day/daypart mix (built in notebook 04).

# COMMAND ----------

bias_cells = spark.sql("""
  SELECT day_of_week, daypart, sum(risky_discount_amt) AS risky_discount_amt, sum(gross_sales) AS gross_sales
  FROM mv_check_context GROUP BY ALL
""").toPandas()
save_chart(plot_bias_dow_daypart(bias_cells), "14_bias_dow_daypart")

busy = spark.sql("SELECT busyness_quartile, avg_checks_per_day, risky_discount_rate, void_rate FROM mv_location_profile").toPandas()
save_chart(plot_bias_busyness(busy), "15_bias_store_busyness")

raw_adj = spark.sql(f"""
  SELECT employee_id, risky_discount_rate, risky_discount_oe
  FROM mv_employee_features WHERE n_checks >= {MIN_CHECKS_FOR_MODEL} AND gross_sales > 0
""").toPandas()
save_chart(plot_raw_vs_adjusted(raw_adj), "16_raw_vs_context_adjusted")

# COMMAND ----------

# MAGIC %md
# MAGIC ### Benford by location (table for follow-up)
# MAGIC Locations whose discretionary discount amounts deviate most from the **chain-wide** digit profile (and from Benford).
# MAGIC Needs ≥ 300 discounts per location to be meaningful.

# COMMAND ----------

benford_loc = spark.sql("""
  SELECT location_id,
         CAST(substr(regexp_replace(CAST(CAST(discount_amt AS DECIMAL(12, 2)) AS STRING), '[^1-9]', ''), 1, 1) AS INT) AS first_digit,
         count(*) AS n
  FROM st_discounts
  WHERE discount_category IN ('MANAGER_COMP', 'SERVICE_RECOVERY') AND discount_amt >= 1
  GROUP BY ALL
""").toPandas().dropna()
chain_profile = digit_shares(benford_loc.groupby("first_digit", as_index=False)["n"].sum())
rows = [(loc, int(g["n"].sum()), benford_mad(g), benford_mad(g, expected=chain_profile))
        for loc, g in benford_loc.groupby("location_id") if g["n"].sum() >= 300]
if rows:
    display(pd.DataFrame(rows, columns=["location_id", "n_discounts", "mad_vs_benford", "mad_vs_chain"])
            .sort_values("mad_vs_chain", ascending=False).head(20))
else:   # e.g. the 1-week dev sample: no store reaches 300 discretionary discounts
    print("Not enough discretionary discounts per store (>= 300) for a per-store Benford comparison in this period.")
