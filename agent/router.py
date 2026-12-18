"""Rotates LLM calls across free-tier providers (one key each).

Each provider is tried in turn. On a rate limit, quota, server or auth error that
provider goes on cooldown and the call falls through to the next one. Per-minute and
per-day caps are enforced locally so we stay inside each free tier.
"""
import os
import re
import time
from collections import deque
from dataclasses import dataclass, field

import openai


class AllProvidersExhausted(RuntimeError):
    pass


@dataclass
class Provider:
    name: str
    base_url: str
    api_key: str
    models: dict
    rpm: int = 10
    rpd: int = 100
    recent: deque = field(default_factory=deque)  # timestamps of calls in the last minute

    @classmethod
    def from_config(cls, entry):
        key = os.getenv(entry["key_env"], "").strip()
        if not key:
            return None
        base_url = re.sub(r"\$\{(\w+)\}", lambda m: os.getenv(m.group(1), ""), entry["base_url"])
        if "//" not in base_url or "/accounts//" in base_url:
            return None  # e.g. Cloudflare without an account id
        return cls(entry["name"], base_url, key, entry["models"],
                   entry.get("rpm", 10), entry.get("rpd", 100))


def _default_client(p: Provider):
    return openai.OpenAI(base_url=p.base_url, api_key=p.api_key, max_retries=0, timeout=90)


class Router:
    BACKOFF_BASE = 30          # seconds; doubles per consecutive failure
    BACKOFF_MAX = 3600
    AUTH_COOLDOWN = 24 * 3600  # bad/revoked key: skip for a day

    def __init__(self, providers, memory, client_factory=_default_client, clock=time.time):
        self.providers = [p for p in providers if p]
        self.memory = memory
        self.clock = clock
        self._clients = {p.name: client_factory(p) for p in self.providers}
        self._cursor = 0

    @classmethod
    def from_config(cls, cfg, memory, **kw):
        return cls([Provider.from_config(e) for e in cfg["providers"]], memory, **kw)

    # ---- availability ----
    def _available(self, p: Provider):
        now = self.clock()
        cooldown_until, _, _ = self.memory.get_state(p.name)
        if cooldown_until > now:
            return False
        while p.recent and now - p.recent[0] > 60:
            p.recent.popleft()
        if len(p.recent) >= p.rpm:
            return False
        return self.memory.requests_today(p.name) < p.rpd

    def _order(self):
        """Round-robin start point so load spreads evenly across providers."""
        n = len(self.providers)
        start = self._cursor % n if n else 0
        self._cursor += 1
        return self.providers[start:] + self.providers[:start]

    # ---- failure handling ----
    def _cooldown(self, p, err, seconds=None):
        _, fails, _ = self.memory.get_state(p.name)
        fails += 1
        if seconds is None:
            seconds = min(self.BACKOFF_BASE * 2 ** (fails - 1), self.BACKOFF_MAX)
        self.memory.set_state(p.name, self.clock() + seconds, fails, str(err)[:300])
        self.memory.log("provider_cooldown", provider=p.name, seconds=seconds, error=str(err)[:300])

    @staticmethod
    def _retry_after(err):
        try:
            return float(err.response.headers.get("retry-after"))
        except (AttributeError, TypeError, ValueError):
            return None

    # ---- main entry point ----
    def chat(self, messages, tier="fast", max_tokens=2048, temperature=0.7):
        """Return (text, provider_name). Tries every available provider once."""
        if not self.providers:
            raise AllProvidersExhausted("No provider keys configured. Fill in .env.")
        errors = []
        for p in self._order():
            if not self._available(p):
                continue
            model = p.models.get(tier) or next(iter(p.models.values()))
            p.recent.append(self.clock())
            try:
                resp = self._clients[p.name].chat.completions.create(
                    model=model, messages=messages, max_tokens=max_tokens, temperature=temperature)
            except openai.RateLimitError as e:
                self._cooldown(p, e, self._retry_after(e))
            except openai.AuthenticationError as e:
                self._cooldown(p, e, self.AUTH_COOLDOWN)
            except openai.PermissionDeniedError as e:
                self._cooldown(p, e, self.AUTH_COOLDOWN)
            except (openai.APIStatusError, openai.APIConnectionError, openai.APITimeoutError) as e:
                self._cooldown(p, e)
            else:
                text = (resp.choices[0].message.content or "") if resp.choices else ""
                tokens = getattr(getattr(resp, "usage", None), "total_tokens", 0) or 0
                self.memory.add_usage(p.name, tokens)
                self.memory.set_state(p.name, 0, 0, None)
                if text.strip():
                    return text, p.name
                self._cooldown(p, "empty response")
                errors.append(f"{p.name}: empty response")
                continue
            errors.append(f"{p.name}: {self.memory.get_state(p.name)[2]}")
        raise AllProvidersExhausted("; ".join(errors) or "All providers on cooldown or at daily cap.")

    def status(self):
        now = self.clock()
        rows = []
        for p in self.providers:
            cd, fails, err = self.memory.get_state(p.name)
            rows.append({"provider": p.name, "today": self.memory.requests_today(p.name),
                         "rpd": p.rpd, "cooldown_s": max(0, int(cd - now)),
                         "fails": fails, "last_error": err})
        return rows
