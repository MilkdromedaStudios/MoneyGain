"""One agent cycle: pick topic -> research -> write -> self-critique/revise -> publish."""
import json
from datetime import date

from . import publish, tools


class Agent:
    def __init__(self, cfg, router, memory, log=print):
        self.cfg, self.router, self.memory, self.log = cfg, router, memory, log
        self.niche = cfg["niche"]
        self.limits = cfg["limits"]

    def _ask(self, system, user, tier="fast", max_tokens=1500, temperature=0.7):
        text, provider = self.router.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            tier=tier, max_tokens=max_tokens, temperature=temperature)
        self.log(f"  ↳ answered by {provider} ({tier})")
        return text

    def _ask_json(self, system, user, **kw):
        for _ in range(2):
            try:
                return tools.parse_json(self._ask(system, user, temperature=0.3, **kw))
            except (json.JSONDecodeError, ValueError):
                user += "\n\nReturn ONLY one valid JSON object."
        raise ValueError("model did not return valid JSON")

    # ---- steps ----
    def pick_topic(self):
        trends = tools.trending_topics(self.niche)
        done = self.memory.titles()
        self.log(f"[1/5] picking topic from {len(trends)} trending items, {len(done)} past posts")
        return self._ask_json(
            "You are the editor of a niche website. You choose article topics that real searchers "
            "need answered and that the site can cover better than existing pages.",
            f"Niche: {self.niche['name']} - {self.niche['description']}\n"
            f"Audience: {self.niche['audience']}\n"
            f"Trending discussions this week:\n{json.dumps(trends, indent=1)}\n"
            f"Already published (do NOT repeat or closely overlap):\n{json.dumps(done)}\n\n"
            "Pick ONE evergreen, search-friendly topic. Return JSON: "
            '{"title": str, "angle": str, "search_queries": [3 strings], "summary": "1 sentence"}')

    def research(self, plan):
        self.log(f"[2/5] researching: {plan['title']}")
        sources, seen = [], set()
        for q in plan.get("search_queries", [])[:3]:
            for hit in tools.web_search(q, max_results=4):
                url = hit.get("url")
                if not url or url in seen or len(sources) >= self.limits["max_pages_fetched"]:
                    continue
                seen.add(url)
                text = tools.fetch_page(url)
                if not text.startswith("[fetch failed"):
                    sources.append({"n": len(sources) + 1, "url": url,
                                    "title": hit.get("title"), "text": text})
        self.log(f"      {len(sources)} sources fetched")
        self.memory.log("research", title=plan["title"], urls=[s["url"] for s in sources])
        return sources

    def write(self, plan, sources, feedback=None, previous=None):
        affiliates = self.cfg.get("affiliate_links") or []
        src = "\n\n".join(f"[{s['n']}] {s['title']} ({s['url']})\n{s['text']}" for s in sources)
        task = (f"Write the article '{plan['title']}'. Angle: {plan['angle']}.\n"
                f"Audience: {self.niche['audience']}.\n\n"
                "Rules:\n- Markdown, 900-1500 words, H2/H3 headings, no H1.\n"
                "- Only state facts supported by the sources; cite them inline as [n](url).\n"
                "- Be concrete and practical: specific steps, numbers, trade-offs. No filler or hype.\n"
                "- Never invent prices, specs, quotes, statistics, or personal experiences.\n"
                "- End with a short '## Sources' list.\n")
        if affiliates:
            task += ("- You MAY link these products, only where genuinely relevant, using exactly "
                     f"these URLs: {json.dumps(affiliates)}\n")
        task += f"\nSOURCES:\n{src or '(none found: write only well-established general advice)'}"
        if feedback:
            task += f"\n\nPREVIOUS DRAFT:\n{previous}\n\nEDITOR FEEDBACK TO FIX:\n{feedback}\nRewrite fully."
        return self._ask("You are a careful, expert writer for a trusted niche website.", task,
                         tier="strong", max_tokens=4000)

    def critique(self, plan, draft):
        return self._ask_json(
            "You are a strict editor. You reject thin, generic, unsupported or spammy articles.",
            f"Title: {plan['title']}\n\nDRAFT:\n{draft}\n\n"
            "Score 1-10 for usefulness to a real reader, factual care, originality and readability. "
            'Return JSON: {"score": number, "issues": [strings], "verdict": "publish"|"revise"}',
            tier="strong", max_tokens=800)

    # ---- full cycle ----
    def run_cycle(self, dry_run=False):
        if self.memory.published_today() >= self.limits["posts_per_day"]:
            self.log("Daily post cap reached; skipping.")
            return None
        plan = self.pick_topic()
        sources = self.research(plan)
        self.log("[3/5] writing draft")
        draft = self.write(plan, sources)
        score, review = 0, {}
        for rnd in range(self.limits["max_revisions"] + 1):
            review = self.critique(plan, draft)
            score = float(review.get("score", 0))
            self.log(f"[4/5] critique round {rnd + 1}: score {score}")
            if score >= self.limits["min_critique_score"]:
                break
            if rnd < self.limits["max_revisions"]:
                draft = self.write(plan, sources, "\n".join(review.get("issues", [])), draft)

        slug = f"{tools.slugify(plan['title'])}"
        if score < self.limits["min_critique_score"]:
            self.memory.add_post(slug, plan["title"], plan["angle"], score, "rejected")
            self.memory.log("rejected", title=plan["title"], review=review)
            self.log(f"Rejected (score {score} < {self.limits['min_critique_score']}).")
            return None

        publish.save_post(slug, plan["title"], plan.get("summary", ""), draft)
        n = publish.build_site(self.cfg)
        self.log(f"[5/5] built site with {n} posts")
        status = "built"
        if not dry_run:
            publish.deploy(self.cfg)
            status = "published"
            self.log("      deployed to Cloudflare Pages")
        self.memory.add_post(slug, plan["title"], plan["angle"], score, status)
        self.memory.log(status, title=plan["title"], score=score, day=date.today().isoformat())
        return slug
