"""LangGraph agent: an LLM node that decides which tool to call, a tool node that runs it,
and a loop back until the LLM has enough to answer.

        START -> agent --(tool calls?)--> tools -> agent -> ... -> END

If no ANTHROPIC_API_KEY is set, `ask()` falls back to a small rule-based router that calls the same
tools, so the demo still works offline (answers are templated instead of written by the LLM).
"""
import json
import os
import re
import sys
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from agent import tools as T  # noqa: E402

SYSTEM_PROMPT = """You are FraudLens, an analyst assistant for suspicious-review detection on Amazon Electronics
reviews (Amazon Reviews 2023, McAuley Lab). You answer ONLY from tool results; never invent numbers.

Database ({dialect}, read-only). Main objects:
- v_reviewer: one row per scored reviewer = reviewer_features + reviewer_scores. Columns: reviewer_id, n_reviews,
  span_days, reviews_per_day, max_reviews_one_day, avg_rating, rating_std, pct_five_star, pct_one_star,
  verified_ratio, avg_abs_dev_from_product, dup_text_ratio, avg_review_len, avg_helpful_votes, n_stores,
  top_store_share, first_review_date, last_review_date, anomaly_score (higher = more unusual),
  anomaly_rank (1 = most unusual), anomaly_pct (100 = most unusual), model_flag, rule_burst,
  rule_extreme_ratings, rule_low_verified, rule_duplicate_text, rule_high_volume, n_rules, is_flagged, reasons.
- product_stats(parent_asin, product_title, store, main_category, listed_avg_rating, price, n_reviews, avg_rating,
  n_flagged_reviews, n_flagged_reviewers, unverified_share, avg_rating_unflagged_only, flagged_share,
  rating_inflation)
- store_stats(store, n_products, n_reviews, avg_rating, n_flagged_reviews, n_flagged_reviewers, unverified_share,
  flagged_share)
- monthly_trends(review_month 'YYYY-MM', n_reviews, n_flagged_reviews, n_reviewers, unverified_share, avg_rating,
  flagged_share)
- flagged_reviews(reviewer_id, parent_asin, product_title, store, rating, verified_purchase, helpful_vote,
  review_date, title, text_snippet): every review written by a flagged reviewer.

Key facts: is_flagged = model_flag (top {top_pct}% by Isolation Forest score) OR at least 2 rules. Only reviewers
with {min_reviews}+ reviews in the working set are scored. There are no fraud labels, so a flag means "unusual", not
"proven fraud". There is no seller id; stores are the closest thing.

Tools: run_sql for lookups and aggregates; explain_reviewer for "why was X flagged"; score_profile for
"what if" questions; make_chart when a picture helps (trends, rankings); dataset_overview for summaries.
Prefer few, well-aimed queries with ORDER BY and LIMIT. Answer concisely in plain English, quote the key
numbers, and mention which tool/query they came from. Say so if the data cannot answer the question."""


def build_graph(llm):
    llm_with_tools = llm.bind_tools(T.TOOLS)
    prompt = SYSTEM_PROMPT.format(top_pct=config.CONTAMINATION_TOP_PCT, min_reviews=config.MIN_REVIEWS_TO_SCORE,
                                   dialect=T.sql_dialect())

    def agent_node(state: MessagesState):
        return {"messages": [llm_with_tools.invoke([SystemMessage(prompt)] + state["messages"])]}

    g = StateGraph(MessagesState)
    g.add_node("agent", agent_node)
    g.add_node("tools", ToolNode(T.TOOLS))
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
    g.add_edge("tools", "agent")
    return g.compile()


_GRAPH = None


def llm_provider() -> str | None:
    """Which LLM to use: Gemini if GOOGLE_API_KEY is set, else Claude if ANTHROPIC_API_KEY is set."""
    if os.environ.get("GOOGLE_API_KEY"):
        return "gemini"
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "claude"
    return None


def llm_model_name() -> str:
    if llm_provider() == "gemini":
        return os.environ.get("FRAUDLENS_GEMINI_MODEL", "gemini-3.6-flash")
    return config.LLM_MODEL


def get_graph():
    global _GRAPH
    if _GRAPH is None:
        if llm_provider() == "gemini":
            from langchain_google_genai import ChatGoogleGenerativeAI
            # Short timeout and few retries: on the free tier a busy model should fail fast
            # (ask() then falls back to the offline answer) instead of hanging the chat.
            llm = ChatGoogleGenerativeAI(model=llm_model_name(), max_output_tokens=1500,
                                         max_retries=1, timeout=60)
        else:
            from langchain_anthropic import ChatAnthropic
            llm = ChatAnthropic(model=llm_model_name(), max_tokens=1500)
        _GRAPH = build_graph(llm)
    return _GRAPH


def llm_available() -> bool:
    return llm_provider() is not None


def _summarise_run(messages) -> dict:
    """Pull the final answer and a log of tool calls out of the message list."""
    calls, results = [], {}
    for m in messages:
        if isinstance(m, AIMessage):
            for tc in m.tool_calls or []:
                calls.append({"id": tc["id"], "tool": tc["name"], "args": tc["args"]})
        if isinstance(m, ToolMessage):
            results[m.tool_call_id] = m.content
    for c in calls:
        c["result_preview"] = str(results.get(c["id"], ""))[:600]
    final = next((m for m in reversed(messages) if isinstance(m, AIMessage) and not m.tool_calls), None)
    answer = final.content if final else "(no answer)"
    if isinstance(answer, list):  # content blocks
        answer = "".join(b.get("text", "") for b in answer if isinstance(b, dict))
    return {"answer": answer, "tool_calls": calls}


def ask(question: str, history: list[dict] | None = None, graph=None) -> dict:
    """Answer one question. history = [{"role": "user"|"assistant", "content": str}, ...]."""
    T.CHART_SINK.clear()
    if graph is None and not llm_available():
        out = offline_answer(question)
    else:
        msgs = [HumanMessage(h["content"]) if h["role"] == "user" else AIMessage(h["content"])
                for h in (history or [])[-8:]]
        try:
            result = (graph or get_graph()).invoke({"messages": msgs + [HumanMessage(question)]},
                                                   {"recursion_limit": 16})
            out = _summarise_run(result["messages"])
            out["mode"] = "llm"
        except Exception as e:  # LLM busy / quota / network: still answer, from the offline router
            T.CHART_SINK.clear()
            out = offline_answer(question)
            out["answer"] = (f"_(The AI model did not respond: {type(e).__name__}. "
                             f"Showing the offline answer instead.)_\n\n" + out["answer"])
            out["mode"] = "offline-fallback"
    out["charts"] = list(T.CHART_SINK)
    return out


# ---------------------------------------------------------------- offline fallback (no API key)
def _call(tool, **args):
    res = tool.invoke(args)
    return json.loads(res), {"tool": tool.name, "args": args, "result_preview": res[:600]}


def offline_answer(q: str) -> dict:
    ql = q.lower()
    calls = []
    rid = re.search(r"\b(A[A-Z0-9]{19,35})\b", q)
    if rid:
        d, c = _call(T.explain_reviewer, reviewer_id=rid.group(1)); calls.append(c)
        if "error" in d:
            ans = d["error"]
        else:
            ans = (f"Reviewer {d['reviewer_id']} is ranked #{d['anomaly_rank']} of {d['out_of']:,} "
                   f"(more unusual than {d['anomaly_percentile']:.1f}% of scored reviewers). "
                   f"Flagged: {'yes' if d['is_flagged'] else 'no'}; rules triggered: "
                   f"{', '.join(d['rules_triggered']) or 'none'}. Why: {d['reasons']}. "
                   f"They wrote {d['features']['n_reviews']:.0f} reviews, up to "
                   f"{d['features']['max_reviews_one_day']:.0f} in one day, "
                   f"{d['features']['verified_ratio'] * 100:.0f}% verified. {d['note']}")
    elif "store" in ql:
        sql = ("SELECT store, n_reviews, n_flagged_reviewers, flagged_share, unverified_share FROM store_stats "
               "WHERE n_reviews >= 20 ORDER BY flagged_share DESC, n_flagged_reviewers DESC LIMIT 10")
        d, c = _call(T.run_sql, query=sql); calls.append(c)
        calls.append(_call(T.make_chart, query=sql, chart_type="bar", x="store", y="flagged_share",
                           title="Stores with the highest share of reviews from flagged reviewers")[1])
        top = d["rows"][:3]
        ans = "Stores with the highest share of reviews from flagged reviewers: " + "; ".join(
            f"{r['store']} ({r['flagged_share'] * 100:.1f}% of {r['n_reviews']} reviews, "
            f"{r['n_flagged_reviewers']} flagged reviewers)" for r in top) + "."
    elif "product" in ql:
        sql = ("SELECT parent_asin, product_title, store, n_reviews, avg_rating, avg_rating_unflagged_only, "
               "rating_inflation, flagged_share FROM product_stats WHERE n_reviews >= 10 "
               "ORDER BY rating_inflation DESC LIMIT 10")
        d, c = _call(T.run_sql, query=sql); calls.append(c)
        top = d["rows"][:3]
        ans = "Products whose average rating is most inflated by flagged reviewers: " + "; ".join(
            f"{r['product_title']} ({r['avg_rating']:.2f} vs {r['avg_rating_unflagged_only']:.2f} without them)"
            for r in top) + "."
    elif any(w in ql for w in ("trend", "month", "over time", "year")):
        sql = "SELECT review_month, n_reviews, n_flagged_reviews, flagged_share FROM monthly_trends ORDER BY review_month"
        d, c = _call(T.make_chart, query=sql, chart_type="line", x="review_month", y="flagged_share",
                     title="Share of reviews written by flagged reviewers, by month"); calls.append(c)
        ans = f"Here is the monthly share of reviews from flagged reviewers ({d.get('points', 0)} months)."
    elif any(w in ql for w in ("summar", "overview", "how many", "how big", "dataset")):
        d, c = _call(T.dataset_overview); calls.append(c)
        k = d["counts"]
        ans = (f"{d['review_period']['reviews']:,} cleaned reviews from {d['review_period']['first_month']} to "
               f"{d['review_period']['last_month']}. {k['reviewers_scored']:,} reviewers had enough history to "
               f"score; {k['flagged']:,} are flagged ({k['model_flagged']:,} by the model's top "
               f"{config.CONTAMINATION_TOP_PCT}%, the rest by 2+ rules).")
    else:  # default: most suspicious reviewers
        sql = ("SELECT reviewer_id, anomaly_rank, n_reviews, max_reviews_one_day, verified_ratio, n_rules, reasons "
               "FROM v_reviewer ORDER BY anomaly_rank LIMIT 10")
        d, c = _call(T.run_sql, query=sql); calls.append(c)
        ans = "Most unusual reviewers: " + "; ".join(
            f"#{r['anomaly_rank']} {r['reviewer_id']} ({r['n_reviews']} reviews, max {r['max_reviews_one_day']}/day, "
            f"{r['verified_ratio'] * 100:.0f}% verified)" for r in d["rows"][:5]) + "."
    note = "" if llm_available() else "\n\n_(Offline mode: no LLM key set, so this answer is templated.)_"
    return {"answer": ans + note,
            "tool_calls": calls, "mode": "offline"}


if __name__ == "__main__":
    q = " ".join(sys.argv[1:]) or "Who are the most suspicious reviewers?"
    r = ask(q)
    print(r["answer"])
    for c in r["tool_calls"]:
        print(f"  [{c['tool']}] {json.dumps(c['args'])[:160]}")
