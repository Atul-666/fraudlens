"""Tests for the agent tools and the LangGraph loop (no API key needed).

The LLM is replaced by a scripted fake model that emits tool calls, so we test the real graph wiring:
agent node -> tool node -> agent node -> final answer.
Run:  DATABASE_URL=... DATABASE_URL_READONLY=... python -m pytest -q tests/test_agent.py
"""
import json
import sys
from pathlib import Path

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import graph as G  # noqa: E402
from agent import tools as T  # noqa: E402


class ScriptedLLM(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kw):
        return self


def test_sql_tool_blocks_writes():
    for bad in ("DELETE FROM store_stats", "SELECT 1; DROP TABLE store_stats", "UPDATE x SET y=1"):
        assert "error" in json.loads(T.run_sql.invoke({"query": bad}))


def test_sql_tool_adds_limit_and_returns_rows():
    out = json.loads(T.run_sql.invoke({"query": "SELECT reviewer_id, anomaly_rank FROM v_reviewer ORDER BY anomaly_rank"}))
    assert "LIMIT" in out["sql"] and out["rows"][0]["anomaly_rank"] == 1


def test_explain_reviewer_live_score_matches_stored():
    top = json.loads(T.run_sql.invoke({"query": "SELECT reviewer_id FROM v_reviewer ORDER BY anomaly_rank LIMIT 1"}))
    d = json.loads(T.explain_reviewer.invoke({"reviewer_id": top["rows"][0]["reviewer_id"]}))
    assert abs(d["live_model_score"] - d["stored_score"]) < 1e-3
    assert d["is_flagged"] and d["example_reviews"]


def test_score_profile_burst_is_suspicious():
    d = json.loads(T.score_profile.invoke({"max_reviews_one_day": 30, "reviews_per_day": 30, "n_reviews": 30,
                                           "verified_ratio": 0.0, "pct_five_star": 1.0}))
    assert d["more_anomalous_than_pct_of_reviewers"] > 90 and "burst" in d["rules_triggered"]


def test_graph_loop_with_scripted_llm():
    llm = ScriptedLLM(responses=[
        AIMessage("", tool_calls=[{"name": "run_sql", "id": "c1",
                                   "args": {"query": "SELECT store, flagged_share FROM store_stats ORDER BY flagged_share DESC LIMIT 3"}}]),
        AIMessage("", tool_calls=[{"name": "make_chart", "id": "c2",
                                   "args": {"query": "SELECT store, flagged_share FROM store_stats ORDER BY flagged_share DESC LIMIT 5",
                                            "chart_type": "bar", "x": "store", "y": "flagged_share", "title": "Top stores"}}]),
        AIMessage("Store X has the highest flagged share."),
    ])
    out = G.ask("Which stores look suspicious?", graph=G.build_graph(llm))
    assert out["answer"] == "Store X has the highest flagged share."
    assert [c["tool"] for c in out["tool_calls"]] == ["run_sql", "make_chart"]
    assert len(out["charts"]) == 1


def test_offline_mode_answers():
    for q in ("Who are the most suspicious reviewers?", "Which stores look suspicious?",
              "Show the trend over time", "Summarize the dataset", "Which products are inflated?"):
        out = G.offline_answer(q)
        assert out["tool_calls"] and "error" not in out["answer"].lower()
