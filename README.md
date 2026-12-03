# Hiring Signal Agent (built on Crustdata)

Type a plain-English request, for example *"Seed to Series B AI startups in India hiring AI engineers"*. The agent returns:

- **companies hiring for that role right now**, with their funding, headcount and growth
- **the founder or CTO** to contact at each one, with a LinkedIn link
- **a short personal outreach message** for each person, written from the **About you** details (name, job-hunting domain, best project and its link). These are saved in the browser, and `profile.md` is used if they're left blank

You can download the results as a CSV or send them to a Google Sheet through n8n.

The whole run makes **3 Crustdata API calls and takes about 5 seconds**, however many companies it finds.

## How it works

```
"Seed to Series B AI startups in India hiring AI engineers"
        │
        ▼
1. Plan        Claude/Gemini (or a rule-based parser) → countries, funding rounds, title keywords
2. Jobs        POST /job/search      up to 60 fresh roles (last 90 days) whose title has an AI word AND a role word,
                                     at companies in the right country and funding stage
3. Companies   POST /company/search  one call: funding, headcount, growth for the top 10 hiring companies
4. People      POST /person/search   one call: CXOs / owners at those 10 companies (up to 3 each), ranked CTO > founder > CEO
5. Outreach    Claude/Gemini (or templates) one call: a message per company, based on its open roles,
                                     funding, and the sender's profile in profile.md
```

### Design choices

- **Start from job posts.** My first version started from `/company/search` with an industry filter, and only 8 companies matched. The industry tag is sparse, but job titles aren't. Starting from live job posts found 27 hiring companies for the same request. A job post is also the hiring signal itself.
- **Batch calls.** The Starter tier allows 5 requests per minute. Calling the jobs and people endpoints once per company would take minutes, so the agent passes all company IDs in a single `in` filter and makes 3 calls in total.
- **Cache on disk.** Responses are cached for 24 hours (`cache/`), so a demo can be re-run for free. Tick "live data" in the UI or pass `--fresh` in the CLI to skip the cache.
- **Keep working without an LLM key.** If neither `ANTHROPIC_API_KEY` nor `GEMINI_API_KEY` is set, the agent uses a rule-based parser and template messages, so it still runs end to end.

## Run it

```bash
./start.sh            # builds the UI and serves everything on http://localhost:8000
```

Or from the terminal:

```bash
.venv/bin/python cli.py "Seed to Series B AI startups in India hiring AI engineers"
```

The CLI saves its results to `out/last_run.json` and `out/last_run.csv`.

### Configuration (`.env`)

Copy `.env.example` to `.env` and fill in your keys.

| Variable | Required | What it does |
|---|---|---|
| `CRUSTDATA_API_KEY` | yes | Crustdata API key (app.crustdata.com → API keys) |
| `ANTHROPIC_API_KEY` | no | Uses Claude (`claude-opus-5-5`) to parse the request and write the messages |
| `GEMINI_API_KEY` | no | Uses Gemini instead, if no Claude key is set (free key at aistudio.google.com/apikey) |
| `GEMINI_MODEL` | no | Gemini model, default `gemini-2.5-flash` |
| `N8N_WEBHOOK_URL` | no | Turns on the "Send to Google Sheet" button |

### Google Sheets through n8n

1. In n8n, go to **Import from file** and choose `n8n/hiring-signals-to-sheets.json`.
2. Open the **Append to Google Sheet** node, connect your Google account and paste your sheet URL. Add a header row to the sheet: `company, website, funding, last_raise, headcount, growth_6m_pct, open_roles, top_role_url, contact_name, contact_title, contact_linkedin, subject, message`.
3. Activate the workflow and copy the production webhook URL into `N8N_WEBHOOK_URL`.

## Cost

I measured this on a self-serve account. With the funding filter on, a live run costs about **0.23 credits per result returned**. A full run (up to 60 job posts, 10 companies, about 30 people) costs **15–25 credits**. Cached re-runs are free, so rehearse a demo on cached data and switch to live data only for the final take. `GET /account/credits` shows your balance and costs nothing.

## Files

```
agent/crustdata.py   API client: auth headers, cache, 429 retry, call log
agent/pipeline.py    the 5-step agent (yields progress events)
agent/llm.py         Claude/Gemini query parser + outreach writer, with rule/template fallback
agent/export.py      CSV + n8n webhook
server.py            FastAPI: streaming /api/run, CSV and n8n export, serves the UI
cli.py               terminal runner
web/                 React (Vite) UI
n8n/                 importable n8n workflow
FEEDBACK.md          product and docs feedback from building this
profile.md           the sender profile used in outreach
```
