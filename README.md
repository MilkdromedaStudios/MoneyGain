# MoneyGain

An autonomous content agent. It rotates across **free LLM tiers** (one key per provider), researches a niche, writes sourced articles, critiques its own drafts, and publishes the ones that pass to a static site on Cloudflare Pages. The site earns through affiliate links, and later through ads once it has traffic.

## How it works
```
pick topic (Reddit/HN trends, avoids repeats)
  → research (web search + page extraction, keeps source URLs)
  → write (strong model, inline citations, approved affiliate links only)
  → critique (score 1-10) → revise up to 2× → discard if < 8
  → save Markdown → build HTML + sitemap → deploy
```
`agent/router.py` handles the key rotation. It works round-robin across providers and enforces local per-minute and per-day caps for each one. A 429 sends that provider into cooldown (it honours `Retry-After`), 5xx errors trigger exponential backoff, and a bad key is parked for 24h. In every case the call falls through to the next provider. Usage and cooldowns are kept in `data/agent.db`, so they survive restarts.

## Setup
```bash
pip install -r requirements.txt
cp .env.example .env          # add one free key per provider you signed up for
python main.py ping           # checks each key with a tiny call
python main.py run-once --dry-run   # full cycle, builds site/public/ without deploying
python main.py run-forever    # autonomous loop
python main.py status         # key health, usage today, recent posts
pytest
```
Free keys: Groq, Google AI Studio (Gemini), Cerebras, Mistral, OpenRouter (`:free` models), GitHub Models, and Cloudflare Workers AI. For search, add a free Tavily or Brave key. Keyless DuckDuckGo is the fallback but it blocks most cloud servers.

**Always running:** push this to a GitHub repo, add the keys as Actions secrets, and `.github/workflows/agent.yml` runs a cycle every 6 hours.

## Before you turn it loose
1. **Choose your niche** in `config.yaml`. Narrow and specific beats broad.
2. Create the Cloudflare Pages project (`npx wrangler pages project create <name>`) and set `site.base_url`.
3. Join an affiliate program and add the links under `affiliate_links`.
4. Read the first 5–10 `--dry-run` articles yourself before letting it deploy unattended.

## Rules it keeps to (don't remove them)
- Use **one account per provider**. Stacking accounts on one provider breaks its terms and gets the keys banned.
- **Low volume plus a quality gate.** Google penalizes mass-produced AI content, and a deindexed site earns $0.
- An AI-assistance note and an affiliate disclosure appear on every page, and affiliate links get `rel="sponsored"`.
