"""FraudLens dashboard + chat UI.

Run:  streamlit run app/streamlit_app.py
Needs DATABASE_URL (owner, used to save chat history) and DATABASE_URL_READONLY (agent + dashboard queries).
Set GOOGLE_API_KEY (Gemini) or ANTHROPIC_API_KEY (Claude) for the LLM agent; without one the chat runs offline.
"""
import json
import os
import sys
import uuid
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import plotly.io as pio
import streamlit as st
from sqlalchemy import create_engine, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
# Hosted on Streamlit Community Cloud: API keys come from the app's Secrets settings.
try:
    for _k in ("GOOGLE_API_KEY", "FRAUDLENS_GEMINI_MODEL", "ANTHROPIC_API_KEY"):
        if _k in st.secrets and not os.environ.get(_k):
            os.environ[_k] = str(st.secrets[_k])
except Exception:  # no secrets file: fine, the chat runs offline
    pass
import config  # noqa: E402
from agent import graph as G  # noqa: E402
from agent.tools import reader_engine  # noqa: E402

# ------------------------------------------------------------------ look and feel
BLUE, ORANGE, GREEN, AMBER, PINK, INDIGO = "#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#4F46E5"
RULE_COLORS = {"high_volume": BLUE, "low_verified": ORANGE, "duplicate_text": GREEN,
               "extreme_ratings": AMBER, "burst": PINK}
st.set_page_config(page_title="FraudLens", page_icon="🔎", layout="wide")
st.markdown("""
<style>
.block-container {padding-top: 1.2rem; padding-bottom: 2rem;}
.fl-hero {background: #1E1B4B; color: #FFFFFF; border-radius: 16px; padding: 22px 28px; margin-bottom: 18px;}
.fl-hero h1 {color: #FFFFFF; font-size: 2.1rem; margin: 0 0 4px 0;}
.fl-hero p {color: #C7D2FE; margin: 0; font-size: 0.98rem;}
.fl-pill {display:inline-block; background:#312E81; color:#E0E7FF; border-radius:999px; padding:3px 12px;
          font-size:0.8rem; margin-right:6px; margin-top:10px;}
.fl-card {background:#FFFFFF; border-radius:14px; padding:16px 18px; border:1px solid #E5E7EB;
          box-shadow: 0 1px 2px rgba(16,24,40,.04); height: 100%;}
.fl-card .lbl {color:#6B7280; font-size:0.85rem; margin-bottom:4px;}
.fl-card .val {font-size:1.9rem; font-weight:700; color:#111827; line-height:1.1;}
.fl-card .sub {color:#6B7280; font-size:0.78rem; margin-top:4px;}
.fl-card.b {border-top:4px solid #257de0;} .fl-card.o {border-top:4px solid #f47230;}
.fl-card.g {border-top:4px solid #00b894;} .fl-card.i {border-top:4px solid #4F46E5;}
.fl-card.a {border-top:4px solid #f2a600;}
.fl-why {background:#FFF7ED; border:1px solid #FED7AA; border-radius:12px; padding:12px 16px; color:#7C2D12;}
div[data-testid="stTabs"] button p {font-size: 1rem; font-weight: 600;}
</style>""", unsafe_allow_html=True)


def card(col, label, value, sub="", cls="b"):
    col.markdown(f'<div class="fl-card {cls}"><div class="lbl">{label}</div><div class="val">{value}</div>'
                 f'<div class="sub">{sub}</div></div>', unsafe_allow_html=True)


def style(fig, height=340, legend_top=False):
    fig.update_layout(template="plotly_white", height=height, margin=dict(l=10, r=10, t=48, b=10),
                      font=dict(color="#1F2937", size=12), title_font=dict(size=15, color="#111827"),
                      paper_bgcolor="#FFFFFF", plot_bgcolor="#FFFFFF", hoverlabel=dict(bgcolor="#FFFFFF"),
                      legend=dict(orientation="h", y=1.02, x=1, xanchor="right", yanchor="bottom", title_text="")
                      if legend_top else dict(orientation="h", y=-0.22, title_text=""))
    fig.update_xaxes(showgrid=False, linecolor="#E5E7EB", tickfont=dict(color="#6B7280"))
    fig.update_yaxes(gridcolor="#F0F1F5", zeroline=False, tickfont=dict(color="#6B7280"))
    return fig


def show(fig, key=None):
    st.plotly_chart(fig, width="stretch", config={"displaylogo": False}, key=key)


# ------------------------------------------------------------------ data
@st.cache_data(ttl=600)
def q(sql: str, **params) -> pd.DataFrame:
    with reader_engine().connect() as c:
        return pd.read_sql(text(sql), c, params=params)


@st.cache_data(ttl=600)
def reviewers() -> pd.DataFrame:
    df = q("SELECT * FROM v_reviewer")
    for c in ["model_flag", "is_flagged", "rule_burst", "rule_extreme_ratings", "rule_low_verified",
              "rule_duplicate_text", "rule_high_volume"]:  # SQLite stores these as 0/1
        df[c] = df[c].fillna(0).astype(bool)
    for c in config.FEATURE_COLS:  # percentile of each feature among all scored reviewers (for the radar)
        df[c + "__pct"] = df[c].rank(pct=True) * 100
    return df


@st.cache_resource
def writer_engine():
    return create_engine(config.DATABASE_URL, pool_pre_ping=True)


def save_chat(session_id, role, content):
    try:
        with writer_engine().begin() as c:
            c.execute(text("INSERT INTO chat_sessions (session_id, role, content) VALUES (:s, :r, :c)"),
                      {"s": session_id, "r": role, "c": content})
    except Exception:
        pass


stats = {r["name"]: (json.loads(r["value"]) if isinstance(r["value"], str) else r["value"])
         for r in q("SELECT name, value FROM pipeline_stats").to_dict("records")}
mt_all = q("SELECT * FROM monthly_trends ORDER BY review_month")
rv = reviewers()
RULES = [r for r in RULE_COLORS]

# ------------------------------------------------------------------ sidebar filters
with st.sidebar:
    st.markdown("### 🔎 Filters")
    months = mt_all["review_month"].tolist()
    m_from, m_to = st.select_slider("Review months", options=months, value=(months[0], months[-1]))
    pick_rules = st.multiselect("Reviewers triggering any of these rules", RULES, default=[],
                                help="Leave empty to include everyone")
    only_flagged = st.toggle("Only flagged reviewers", value=False)
    min_reviews = st.slider("Minimum reviews per reviewer", int(rv["n_reviews"].min()), 50, int(rv["n_reviews"].min()))
    st.divider()
    st.markdown("### ⚙️ Status")
    st.markdown(("🟢 **AI agent:** " + G.llm_model_name()) if G.llm_available()
                else "🟡 **Agent:** offline mode (no API key)")
    st.caption(f"Model flag = top {config.CONTAMINATION_TOP_PCT}% by Isolation Forest score · "
               f"flagged = model flag OR 2+ rules")
    if "s01_cleaning_stats" in stats:
        with st.expander("Cleaning funnel"):
            order = ["raw_rows", "after_drop_missing_keys", "after_date_cutoff", "after_user_sample", "after_dedup",
                     "meta_raw_rows", "meta_products"]
            cs = stats["s01_cleaning_stats"]
            st.dataframe(pd.DataFrame([(s_, f"{cs[s_]:,}") for s_ in order if s_ in cs], columns=["step", "rows"]),
                         hide_index=True, width="stretch")

mt = mt_all[(mt_all["review_month"] >= m_from) & (mt_all["review_month"] <= m_to)]
f = rv[rv["n_reviews"] >= min_reviews]
if only_flagged:
    f = f[f["is_flagged"]]
if pick_rules:
    f = f[f[["rule_" + r for r in pick_rules]].any(axis=1)]

# ------------------------------------------------------------------ hero + KPI cards
st.markdown(f"""<div class="fl-hero"><h1>🔎 FraudLens</h1>
<p>Suspicious-reviewer detection on Amazon Reviews 2023 · Electronics. A flag means unusual behaviour, not proven fraud.</p>
<span class="fl-pill">S3 data lake</span><span class="fl-pill">PySpark on EC2</span>
<span class="fl-pill">Isolation Forest + 5 rules</span><span class="fl-pill">PostgreSQL</span>
<span class="fl-pill">LangGraph agent</span></div>""", unsafe_allow_html=True)

n_rev, n_flag_rev = int(mt["n_reviews"].sum()), int(mt["n_flagged_reviews"].sum())
c1, c2, c3, c4, c5 = st.columns(5)
card(c1, "Reviews in range", f"{n_rev:,}", f"{m_from} → {m_to}", "b")
card(c2, "Reviewers scored", f"{len(rv):,}", f"{config.MIN_REVIEWS_TO_SCORE}+ reviews each", "i")
card(c3, "Flagged reviewers", f"{int(rv['is_flagged'].sum()):,}", f"{rv['model_flag'].sum():,} by the model", "o")
card(c4, "Flag rate", f"{rv['is_flagged'].mean() * 100:.2f}%", "of scored reviewers", "a")
card(c5, "Reviews by flagged", f"{n_flag_rev / max(n_rev, 1) * 100:.1f}%", f"{n_flag_rev:,} reviews in range", "g")
st.write("")

tab_over, tab_rev, tab_store, tab_chat = st.tabs(["📊 Overview", "🕵️ Reviewers", "🏬 Stores & products",
                                                  "💬 Ask FraudLens"])

# ------------------------------------------------------------------ overview
with tab_over:
    a, b = st.columns(2)
    fig = px.bar(mt, x="review_month", y="n_reviews", title="Reviews per month",
                 color_discrete_sequence=[BLUE], labels={"review_month": "", "n_reviews": "Reviews"})
    fig.update_traces(marker_line_width=0, hovertemplate="%{x}<br>%{y:,} reviews<extra></extra>")
    with a:
        show(style(fig))
    fig = px.area(mt, x="review_month", y="flagged_share", title="Share of reviews written by flagged reviewers",
                  color_discrete_sequence=[ORANGE], labels={"review_month": "", "flagged_share": "Share"})
    fig.update_traces(line=dict(width=2.5), hovertemplate="%{x}<br>%{y:.2%} of reviews<extra></extra>")
    fig.update_yaxes(tickformat=".1%")
    with b:
        show(style(fig))
    st.caption(f"The dataset ends in {months[-1]}, so the last months are partial and look low.")

    a, b = st.columns(2)
    rc = pd.DataFrame({"rule": RULES, "reviewers": [int(rv["rule_" + r].sum()) for r in RULES]}).sort_values("reviewers")
    fig = px.bar(rc, x="reviewers", y="rule", orientation="h", color="rule", color_discrete_map=RULE_COLORS,
                 text="reviewers", title="Reviewers triggering each rule", labels={"rule": "", "reviewers": "Reviewers"})
    fig.update_traces(texttemplate="%{text:,}", textposition="outside", marker_line_width=0, showlegend=False,
                      hovertemplate="%{y}: %{x:,} reviewers<extra></extra>")
    with a:
        show(style(fig))
    sc = rv[["anomaly_score", "model_flag"]].copy()
    sc["group"] = np.where(sc["model_flag"], "Model-flagged (top 1%)", "Everyone else")
    fig = px.histogram(sc, x="anomaly_score", color="group", nbins=70, title="Anomaly score distribution",
                       color_discrete_map={"Model-flagged (top 1%)": ORANGE, "Everyone else": BLUE},
                       labels={"anomaly_score": "Isolation Forest score (higher = more unusual)"})
    fig.update_layout(bargap=0.05)
    fig.update_yaxes(type="log", dtick=1, title="Reviewers (log scale)")
    with b:
        show(style(fig, legend_top=True))

    if "s03b_sanity_check" in stats:
        st.markdown("#### ✅ Sanity check")
        st.caption("Not an accuracy score (the data has no fraud labels). Real reviewers were pushed into known fake "
                   "patterns and re-scored: a useful model ranks them near the top, while unchanged reviewers stay "
                   "near the middle.")
        inj = stats["s03b_sanity_check"]["injection_check"]
        names = {"burst_unverified_5star": "Burst of unverified 5★", "high_volume_unverified": "High-volume unverified",
                 "copy_paste": "Copy-pasted text", "control_unchanged_rows": "Unchanged (control)"}
        d = pd.DataFrame([(names.get(k, k), v["median_percentile"]) for k, v in inj.items()],
                         columns=["pattern", "median percentile"]).sort_values("median percentile")
        d["kind"] = np.where(d["pattern"].str.contains("control"), "control", "injected")
        fig = px.bar(d, x="median percentile", y="pattern", orientation="h", color="kind", text="median percentile",
                     color_discrete_map={"injected": ORANGE, "control": "#9CA3AF"},
                     labels={"pattern": "", "median percentile": "Median percentile of anomaly score"})
        fig.update_traces(texttemplate="%{text:.1f}", textposition="outside", showlegend=False, marker_line_width=0)
        fig.update_xaxes(range=[0, 108])
        show(style(fig, height=260))

# ------------------------------------------------------------------ reviewers
with tab_rev:
    st.markdown(f"**{len(f):,} reviewers** match the sidebar filters.")
    flagged = f[f["is_flagged"]]
    others = f[~f["is_flagged"]].sample(n=min(6000, int((~f["is_flagged"]).sum())), random_state=1)
    pts = pd.concat([others, flagged])
    pts["status"] = np.where(pts["is_flagged"], "Flagged", "Not flagged")
    fig = px.scatter(pts, x="reviews_per_day", y="verified_ratio", color="status", size="n_reviews", size_max=18,
                     log_x=True, opacity=0.65, title="Every reviewer: speed vs verified purchases (hover for details)",
                     color_discrete_map={"Flagged": ORANGE, "Not flagged": BLUE},
                     hover_data={"reviewer_id": True, "n_reviews": True, "max_reviews_one_day": True,
                                 "anomaly_rank": True, "reviews_per_day": ":.2f", "verified_ratio": ":.0%",
                                 "status": False},
                     labels={"reviews_per_day": "Reviews per day (log)", "verified_ratio": "Verified-purchase share"})
    fig.update_yaxes(tickformat=".0%")
    show(style(fig, height=430, legend_top=True))
    st.caption("Blue = a sample of normal reviewers, orange = all flagged ones. Bottom-right (fast and unverified) "
               "is where fake-review accounts tend to sit.")

    st.markdown("#### Most unusual reviewers · click a row to inspect")
    cols = ["reviewer_id", "anomaly_rank", "anomaly_pct", "n_reviews", "max_reviews_one_day", "verified_ratio",
            "pct_five_star", "dup_text_ratio", "n_rules", "is_flagged", "reasons"]
    table = f.sort_values("anomaly_rank")[cols].head(300)
    ev = st.dataframe(
        table, hide_index=True, width="stretch", height=330, on_select="rerun", selection_mode="single-row",
        column_config={
            "anomaly_pct": st.column_config.ProgressColumn("unusualness", min_value=0, max_value=100, format="%.1f"),
            "verified_ratio": st.column_config.ProgressColumn("verified", min_value=0, max_value=1, format="%.2f"),
            "pct_five_star": st.column_config.ProgressColumn("5★ share", min_value=0, max_value=1, format="%.2f"),
            "dup_text_ratio": st.column_config.ProgressColumn("duplicate text", min_value=0, max_value=1, format="%.2f"),
            "is_flagged": st.column_config.CheckboxColumn("flagged"),
            "reasons": st.column_config.TextColumn("why", width="large")})
    sel = ev.selection.rows if ev and ev.selection else []
    pick = table.iloc[sel[0]]["reviewer_id"] if sel else (table.iloc[0]["reviewer_id"] if len(table) else None)

    if pick:
        r = rv[rv["reviewer_id"] == pick].iloc[0]
        st.markdown(f"#### Reviewer `{pick}`")
        k1, k2, k3, k4 = st.columns(4)
        card(k1, "Unusualness rank", f"#{int(r['anomaly_rank']):,}", f"of {len(rv):,} reviewers", "o")
        card(k2, "Reviews", f"{int(r['n_reviews'])}", f"max {int(r['max_reviews_one_day'])} in one day", "b")
        card(k3, "Verified purchases", f"{r['verified_ratio'] * 100:.0f}%", "of their reviews", "g")
        card(k4, "Rules triggered", f"{int(r['n_rules'])}",
             ", ".join(x for x in RULES if r["rule_" + x]) or "none", "a")
        st.write("")
        st.markdown(f'<div class="fl-why"><b>Why:</b> {r["reasons"]}</div>', unsafe_allow_html=True)
        a, b = st.columns([2, 3])
        labels = [c.replace("_", " ") for c in config.FEATURE_COLS]
        vals = [float(r[c + "__pct"]) for c in config.FEATURE_COLS]
        fig = go.Figure()
        fig.add_trace(go.Scatterpolar(r=[50] * len(labels) + [50], theta=labels + labels[:1], name="Typical (50th pct)",
                                      line=dict(color="#9CA3AF", dash="dot")))
        fig.add_trace(go.Scatterpolar(r=vals + vals[:1], theta=labels + labels[:1], name="This reviewer",
                                      fill="toself", line=dict(color=ORANGE), fillcolor="rgba(244,114,48,0.25)"))
        fig.update_layout(polar=dict(radialaxis=dict(range=[0, 100], ticksuffix="", gridcolor="#E5E7EB")),
                          title="Feature percentiles vs all reviewers")
        with a:
            show(style(fig, height=420, legend_top=True))
        evid = q("SELECT review_date, rating, verified_purchase, store, product_title, text_snippet "
                 "FROM flagged_reviews WHERE reviewer_id = :r ORDER BY review_date LIMIT 50", r=pick)
        evid["verified_purchase"] = evid["verified_purchase"].fillna(0).astype(bool)
        with b:
            st.markdown("**Evidence: their reviews**" if len(evid) else "_No stored reviews (reviewer not flagged)._")
            if len(evid):
                st.dataframe(evid, hide_index=True, width="stretch", height=380,
                             column_config={"rating": st.column_config.NumberColumn("★", format="%.0f"),
                                            "verified_purchase": st.column_config.CheckboxColumn("verified")})

# ------------------------------------------------------------------ stores & products
with tab_store:
    min_n = st.slider("Minimum reviews per store / product", 3, 500, 20)
    stv = q("SELECT store, n_products, n_reviews, n_flagged_reviewers, flagged_share, unverified_share, avg_rating "
            "FROM store_stats WHERE n_reviews >= :n AND n_flagged_reviewers > 0 "
            "ORDER BY n_flagged_reviewers DESC LIMIT 60", n=min_n)
    if len(stv):
        fig = px.treemap(stv, path=[px.Constant("Stores with flagged reviewers"), "store"], values="n_flagged_reviewers",
                         color="flagged_share", color_continuous_scale=["#FFF7ED", "#FDBA74", "#EA580C", "#7C2D12"],
                         hover_data={"n_reviews": ":,", "flagged_share": ":.1%", "avg_rating": ":.2f"},
                         title="Stores: box size = flagged reviewers, colour = share of reviews from flagged reviewers")
        fig.update_traces(textinfo="label+value", marker=dict(line=dict(width=2, color="#FFFFFF")))
        fig.update_layout(coloraxis_colorbar=dict(title="flagged share", tickformat=".0%"))
        show(style(fig, height=460))
    pv = q("SELECT product_title, store, n_reviews, avg_rating, avg_rating_unflagged_only, rating_inflation, "
           "flagged_share FROM product_stats WHERE n_reviews >= :n AND rating_inflation IS NOT NULL "
           "ORDER BY rating_inflation DESC LIMIT 15", n=min_n)
    pv["short"] = pv["product_title"].fillna("(no title)").str.slice(0, 55)
    a, b = st.columns([3, 2])
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=pv["avg_rating_unflagged_only"], y=pv["short"], mode="markers", name="Without flagged",
                             marker=dict(color=BLUE, size=11)))
    fig.add_trace(go.Scatter(x=pv["avg_rating"], y=pv["short"], mode="markers", name="With flagged",
                             marker=dict(color=ORANGE, size=11)))
    for _, row in pv.iterrows():
        fig.add_shape(type="line", x0=row["avg_rating_unflagged_only"], x1=row["avg_rating"], y0=row["short"],
                      y1=row["short"], line=dict(color="#D1D5DB", width=3), layer="below")
    fig.update_layout(title="Products: average rating with vs without flagged reviewers")
    fig.update_xaxes(title="Average stars")
    with a:
        show(style(fig, height=520, legend_top=True))
    with b:
        st.dataframe(pv.drop(columns=["short"]), hide_index=True, width="stretch", height=500,
                     column_config={"rating_inflation": st.column_config.NumberColumn("stars added", format="%.2f"),
                                    "flagged_share": st.column_config.ProgressColumn("flagged share", min_value=0,
                                                                                     max_value=1, format="%.2f")})

# ------------------------------------------------------------------ chat
with tab_chat:
    st.markdown("Ask in plain English. Try: *Who are the 5 most suspicious reviewers?* · *Why was &lt;reviewer id&gt; "
                "flagged?* · *Which stores have the most flagged reviewers?* · *Show the trend over time* · "
                "*Summarize the dataset*")
    if "sid" not in st.session_state:
        st.session_state.sid, st.session_state.chat = uuid.uuid4().hex, []
    for msg in st.session_state.chat:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            for ch in msg.get("charts", []):
                show(style(pio.from_json(ch["figure_json"])), key=f"c{id(ch)}")
            if msg.get("tool_calls"):
                with st.expander(f"How this was answered ({len(msg['tool_calls'])} tool calls)"):
                    for tc in msg["tool_calls"]:
                        st.code(f"{tc['tool']}({json.dumps(tc['args'], indent=1)})", language="json")
    question = st.chat_input("Ask FraudLens...")
    if question:
        history = [{"role": m["role"], "content": m["content"]} for m in st.session_state.chat]
        st.session_state.chat.append({"role": "user", "content": question})
        save_chat(st.session_state.sid, "user", question)
        with st.spinner("Thinking..."):
            try:
                out = G.ask(question, history)
            except Exception as e:
                out = {"answer": f"Sorry, something went wrong: {e}", "tool_calls": [], "charts": []}
        st.session_state.chat.append({"role": "assistant", "content": out["answer"],
                                      "tool_calls": out["tool_calls"], "charts": out["charts"]})
        save_chat(st.session_state.sid, "assistant", out["answer"])
        st.rerun()
