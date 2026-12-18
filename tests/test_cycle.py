"""End-to-end agent cycle with a scripted fake LLM and stubbed network tools."""
import json

import yaml

from agent import loop, publish, tools
from agent.memory import Memory


class FakeRouter:
    def __init__(self, scores):
        self.scores = list(scores)

    def chat(self, messages, tier="fast", **kw):
        user = messages[-1]["content"]
        if "Pick ONE" in user:
            return json.dumps({"title": "How to Pick a Budget Desk Chair",
                               "angle": "what matters under $150",
                               "search_queries": ["budget chair"], "summary": "A guide."}), "fake"
        if "Score 1-10" in user:
            return '```json\n{"score": %s, "issues": ["add detail"], "verdict": "x"}\n```' % self.scores.pop(0), "fake"
        return "## Why it matters\n\nSeat depth matters [1](https://src.example).\n\n## Sources\n- [1](https://src.example)", "fake"


def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(publish, "CONTENT", tmp_path / "content")
    monkeypatch.setattr(publish, "PUBLIC", tmp_path / "public")
    monkeypatch.setattr(tools, "trending_topics", lambda n: [{"title": "chair?", "score": 5}])
    monkeypatch.setattr(tools, "web_search", lambda q, max_results=4: [{"url": "https://src.example", "title": "S"}])
    monkeypatch.setattr(tools, "fetch_page", lambda u: "seat depth text")
    return yaml.safe_load(open(publish.ROOT / "config.yaml"))


def test_cycle_revises_then_builds(tmp_path, monkeypatch):
    cfg = setup(tmp_path, monkeypatch)
    mem = Memory(":memory:")
    slug = loop.Agent(cfg, FakeRouter([5, 9]), mem, log=lambda *a: None).run_cycle(dry_run=True)
    assert slug == "how-to-pick-a-budget-desk-chair"
    html = (tmp_path / "public" / slug / "index.html").read_text()
    assert "Seat depth matters" in html and "affiliate" in html.lower()
    assert (tmp_path / "public" / "sitemap.xml").exists()
    assert mem.recent_posts()[0][2] == "built"


def test_cycle_rejects_low_quality(tmp_path, monkeypatch):
    cfg = setup(tmp_path, monkeypatch)
    mem = Memory(":memory:")
    assert loop.Agent(cfg, FakeRouter([3, 4, 5]), mem, log=lambda *a: None).run_cycle(dry_run=True) is None
    assert mem.recent_posts()[0][2] == "rejected"
    assert not (tmp_path / "content").exists()
