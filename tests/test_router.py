import httpx
import openai
import pytest

from agent.memory import Memory
from agent.router import AllProvidersExhausted, Provider, Router


def _err(cls, status, headers=None):
    req = httpx.Request("POST", "http://x")
    return cls("boom", response=httpx.Response(status, request=req, headers=headers or {}), body=None)


class Resp:
    def __init__(self, text):
        msg = type("M", (), {"content": text})
        self.choices = [type("C", (), {"message": msg})]
        self.usage = type("U", (), {"total_tokens": 10})


class FakeClient:
    """Plays back a script of results (exception or text) for one provider."""
    def __init__(self, script):
        self.script, self.calls = list(script), 0
        self.chat = self
        self.completions = self

    def create(self, **kw):
        self.calls += 1
        item = self.script.pop(0) if self.script else "ok"
        if isinstance(item, Exception):
            raise item
        return Resp(item)


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def make(scripts, rpm=100, rpd=100):
    provs = [Provider(n, "http://x", "k", {"fast": "m"}, rpm, rpd) for n in scripts]
    clients = {n: FakeClient(s) for n, s in scripts.items()}
    clock = Clock()
    r = Router(provs, Memory(":memory:"), client_factory=lambda p: clients[p.name], clock=clock)
    return r, clients, clock


def test_falls_through_on_rate_limit_and_respects_retry_after():
    r, clients, clock = make({
        "a": [_err(openai.RateLimitError, 429, {"retry-after": "120"})],
        "b": ["from b"],
    })
    assert r.chat([{"role": "user", "content": "hi"}]) == ("from b", "b")
    assert r.status()[0]["cooldown_s"] == 120
    # 'a' is skipped while cooling down even though round-robin would start there
    r._cursor = 0
    r.chat([])
    assert clients["a"].calls == 1
    clock.t += 121
    r._cursor = 0
    assert r.chat([])[1] == "a"


def test_server_error_backoff_doubles():
    r, _, clock = make({"a": [_err(openai.InternalServerError, 500),
                              _err(openai.InternalServerError, 503)], "b": []})
    r._cursor = 0
    r.chat([])
    assert r.status()[0]["cooldown_s"] == Router.BACKOFF_BASE
    clock.t += Router.BACKOFF_BASE + 1
    r._cursor = 0
    r.chat([])
    assert r.status()[0]["cooldown_s"] == Router.BACKOFF_BASE * 2


def test_bad_key_parked_for_a_day():
    r, _, _ = make({"a": [_err(openai.AuthenticationError, 401)], "b": []})
    r._cursor = 0
    r.chat([])
    assert r.status()[0]["cooldown_s"] == Router.AUTH_COOLDOWN


def test_round_robin_spreads_load():
    r, _, _ = make({"a": [], "b": [], "c": []})
    used = [r.chat([])[1] for _ in range(6)]
    assert used == ["a", "b", "c", "a", "b", "c"]


def test_daily_and_minute_caps():
    r, _, clock = make({"a": []}, rpm=2, rpd=3)
    r.chat([]); r.chat([])
    with pytest.raises(AllProvidersExhausted):
        r.chat([])  # rpm hit
    clock.t += 61
    r.chat([])
    clock.t += 61
    with pytest.raises(AllProvidersExhausted):
        r.chat([])  # rpd hit


def test_all_exhausted_raises():
    r, _, _ = make({"a": [_err(openai.RateLimitError, 429)], "b": [_err(openai.RateLimitError, 429)]})
    with pytest.raises(AllProvidersExhausted):
        r.chat([])
