"""The two LLM steps: plain English -> search plan, and research -> outreach messages.

Provider is picked from .env: ANTHROPIC_API_KEY -> Claude, else GEMINI_API_KEY -> Gemini.
Without either key, both steps fall back to deterministic rules/templates so the demo
still runs end to end.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

CLAUDE_MODEL = "claude-opus-5-5"
GEMINI_DEFAULT_MODEL = "gemini-2.5-flash"
ROUND_TYPES = ["pre_seed", "seed", "series_a", "series_b", "series_c", "series_d", "series_e"]

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "countries": {"type": "array", "items": {"type": "string"},
                      "description": "Full English country names, e.g. India, United States. Empty = anywhere."},
        "round_types": {"type": "array", "items": {"type": "string", "enum": ROUND_TYPES},
                        "description": "Last funding round types to include. Empty = any."},
        "title_domain_keywords": {"type": "array", "items": {"type": "string"},
                                  "description": "Specialty words, at least one must be in the job title, e.g. AI, ML, LLM, data. Empty = any."},
        "title_role_keywords": {"type": "array", "items": {"type": "string"},
                                "description": "Role words, at least one must be in the job title, e.g. engineer, developer, scientist. Empty = any."},
        "min_headcount": {"type": "integer", "description": "0 = no minimum"},
        "max_headcount": {"type": "integer", "description": "0 = no maximum"},
        "summary": {"type": "string", "description": "One line restating the search in plain English."},
    },
    "required": ["countries", "round_types", "title_domain_keywords", "title_role_keywords",
                 "min_headcount", "max_headcount", "summary"],
    "additionalProperties": False,
}

OUTREACH_SCHEMA = {
    "type": "object",
    "properties": {
        "messages": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "company_id": {"type": "integer"},
                "subject": {"type": "string"},
                "message": {"type": "string"},
            },
            "required": ["company_id", "subject", "message"],
            "additionalProperties": False,
        }},
    },
    "required": ["messages"],
    "additionalProperties": False,
}


def provider() -> str | None:
    if os.environ.get("ANTHROPIC_API_KEY", "").strip():
        return "claude"
    if os.environ.get("GEMINI_API_KEY", "").strip():
        return "gemini"
    return None


def llm_enabled() -> bool:
    return provider() is not None


def llm_label() -> str:
    return {"claude": "Claude", "gemini": "Gemini"}.get(provider() or "", "")


def _structured_call(system: str, prompt: str, schema: dict, max_tokens: int = 16000) -> dict:
    if provider() == "claude":
        return _claude_call(system, prompt, schema, max_tokens)
    return _gemini_call(system, prompt, schema, max_tokens)


def _claude_call(system: str, prompt: str, schema: dict, max_tokens: int) -> dict:
    import anthropic
    # Explicit key + base URL so the app never picks up credentials meant for other tools.
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"].strip(), base_url="https://api.anthropic.com")
    response = client.beta.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=max_tokens,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # if the model declines, the API retries on a fallback model
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
        system=system,
        messages=[{"role": "user", "content": prompt}],
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("Claude declined this request")
    text = next(b.text for b in response.content if b.type == "text")
    return json.loads(text)


def _gemini_call(system: str, prompt: str, schema: dict, max_tokens: int) -> dict:
    """Gemini REST generateContent with JSON output constrained to the schema."""
    import httpx

    model = os.environ.get("GEMINI_MODEL", "").strip() or GEMINI_DEFAULT_MODEL
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {"x-goog-api-key": os.environ["GEMINI_API_KEY"].strip(), "content-type": "application/json"}
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": schema,
            "maxOutputTokens": max_tokens,
        },
    }
    resp = httpx.post(url, headers=headers, json=body, timeout=120)
    if resp.status_code == 400 and "responseJsonSchema" in resp.text:
        # Older API versions don't accept a JSON Schema: describe the shape in the prompt instead.
        body["generationConfig"].pop("responseJsonSchema")
        body["systemInstruction"]["parts"][0]["text"] += (
            "\n\nReply with JSON only, matching this JSON Schema:\n" + json.dumps(schema))
        resp = httpx.post(url, headers=headers, json=body, timeout=120)
    if resp.status_code >= 400:
        raise RuntimeError(f"Gemini returned {resp.status_code}: {resp.text[:300]}")
    data = resp.json()
    candidates = data.get("candidates") or []
    if not candidates:
        raise RuntimeError(f"Gemini returned no answer: {json.dumps(data.get('promptFeedback', {}))[:200]}")
    text = "".join(part.get("text", "") for part in candidates[0].get("content", {}).get("parts", []))
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    return json.loads(text)


# ---------------------------------------------------------------------------
# Step 1: plain English -> search plan
# ---------------------------------------------------------------------------
def parse_query(query: str) -> tuple[dict, str]:
    """Returns (plan, source) where source is 'claude', 'gemini' or 'rules'."""
    if llm_enabled():
        try:
            plan = _structured_call(
                system=("You turn a job seeker's request into a search plan over Crustdata's live job "
                        "listings. Map stages like 'Seed to Series B' to every round type in that range. "
                        "Title keywords are matched as whole words in job titles, so use short words or "
                        "acronyms that appear in real titles (AI, ML, LLM, GenAI; engineer, developer). "
                        "At most 5 per list. If the user says 'startups' and gives no size, set max_headcount "
                        "to 1000."),
                prompt=query,
                schema=PLAN_SCHEMA,
                max_tokens=4000,
            )
            plan["round_types"] = [r for r in plan["round_types"] if r in ROUND_TYPES]
            return plan, provider()
        except Exception as exc:  # fall back rather than failing the demo
            print(f"[llm] query parsing fell back to rules: {exc}")
    return _rule_parse(query), "rules"


COUNTRIES = ["India", "United States", "United Kingdom", "Germany", "Singapore", "Canada",
             "France", "Australia", "Netherlands", "Israel", "United Arab Emirates", "Japan"]
COUNTRY_ALIASES = {"usa": "United States", "us": "United States", "uk": "United Kingdom", "uae": "United Arab Emirates"}
DOMAIN_WORDS = {
    "ai": ["AI", "ML", "LLM", "GenAI"], "ml": ["AI", "ML", "LLM", "GenAI"], "llm": ["AI", "ML", "LLM", "GenAI"],
    "genai": ["AI", "ML", "LLM", "GenAI"], "data": ["data"], "backend": ["backend"], "frontend": ["frontend"],
    "fullstack": ["fullstack", "full stack"], "devops": ["devops"], "mobile": ["mobile", "android", "iOS"],
}
ROLE_WORDS = ["engineer", "developer", "scientist", "designer", "intern", "analyst", "manager"]


def _rule_parse(query: str) -> dict:
    q = query.lower()
    words = set(re.findall(r"[a-z]+", q))

    countries = [c for c in COUNTRIES if c.lower() in q]
    countries += [v for k, v in COUNTRY_ALIASES.items() if k in words and v not in countries]

    stages = ["pre_seed" if s.startswith("pre") else s.replace(" ", "_")
              for s in re.findall(r"(pre[- ]?seed|seed|series\s+[a-e])", q)]
    stages = [re.sub(r"_+", "_", s) for s in stages if re.sub(r"_+", "_", s) in ROUND_TYPES]
    if len(stages) >= 2 and re.search(r"\bto\b|-|through", q):
        i, j = ROUND_TYPES.index(stages[0]), ROUND_TYPES.index(stages[-1])
        rounds = ROUND_TYPES[min(i, j): max(i, j) + 1]
    else:
        rounds = stages
    if not rounds and ("early stage" in q or "early-stage" in q):
        rounds = ["pre_seed", "seed", "series_a"]

    domain: list[str] = []
    for w, kws in DOMAIN_WORDS.items():
        if w in words:
            domain += [k for k in kws if k not in domain]
    roles = [r for r in ROLE_WORDS if r in q] or ["engineer", "developer"]
    if "engineer" in roles and "developer" not in roles:
        roles.append("developer")

    return {
        "countries": countries,
        "round_types": rounds,
        "title_domain_keywords": domain[:5],
        "title_role_keywords": roles[:5],
        "min_headcount": 0,
        "max_headcount": 1000 if "startup" in q else 0,
        "summary": query.strip(),
    }


# ---------------------------------------------------------------------------
# Step 2: research -> personal outreach
# ---------------------------------------------------------------------------
PROFILE_PATH = Path(__file__).resolve().parent.parent / "profile.md"
SENDER_FIELDS = ("name", "domain", "project_name", "project_link", "project_summary")


def clean_sender(sender: dict | None) -> dict:
    """Keeps the known fields, trimmed and length-capped (they go into an LLM prompt)."""
    sender = sender or {}
    out = {k: str(sender.get(k) or "").strip()[:400] for k in SENDER_FIELDS}
    return {k: v for k, v in out.items() if v}


def sender_profile(sender: dict | None = None) -> str:
    """The sender details typed in the UI win; profile.md is the fallback."""
    s = clean_sender(sender)
    if not s:
        return PROFILE_PATH.read_text() if PROFILE_PATH.exists() else ""
    lines = []
    if s.get("name"):
        lines.append(f"Name: {s['name']}")
    if s.get("domain"):
        lines.append(f"Looking for roles in: {s['domain']}")
    if s.get("project_name") or s.get("project_link"):
        proj = s.get("project_name", "their project")
        if s.get("project_summary"):
            proj += f": {s['project_summary']}"
        if s.get("project_link"):
            proj += f" ({s['project_link']})"
        lines.append(f"Best project: {proj}")
    return "\n".join(lines)


def write_outreach(leads: list[dict], sender: dict | None = None) -> tuple[dict[int, dict], str]:
    """Returns ({company_id: {subject, message}}, source)."""
    if not leads:
        return {}, "none"
    if llm_enabled():
        try:
            brief = [{
                "company_id": l["company_id"],
                "company": l["name"],
                "about": (l.get("description") or "")[:500],
                "funding": l.get("funding_label"),
                "headcount": l.get("headcount"),
                "headcount_growth_6m_pct": l.get("growth_6m"),
                "open_roles": [j["title"] for j in l["jobs"][:5]],
                "recipient": l["contact"] and {k: l["contact"][k] for k in ("name", "title", "headline")},
            } for l in leads]
            out = _structured_call(
                system=("You write short cold messages from a job seeker to a startup founder or CTO. "
                        "Each message: under 100 words, first-name greeting, one specific detail about "
                        "the company (a role they are hiring for, what they build, their funding or "
                        "growth), then connect the sender's best project to that company's work in one "
                        "sentence, include the project link exactly as given if there is one, and end "
                        "with a low-friction ask (a 15-minute chat). Sign with the sender's first name. "
                        "Plain, warm, specific. No buzzwords, no flattery, no emojis, no placeholders "
                        "like [Your Name]. Use only facts given below; never invent achievements. "
                        "Format the message as: greeting line, blank line, body, blank line, sign-off. "
                        "Subject line under 8 words.\n\nSender:\n" + sender_profile(sender)),
                prompt="Write one message per company:\n" + json.dumps(brief, indent=1),
                schema=OUTREACH_SCHEMA,
            )
            return {m["company_id"]: m for m in out["messages"]}, provider()
        except Exception as exc:
            print(f"[llm] outreach fell back to templates: {exc}")
    return {l["company_id"]: _template(l, clean_sender(sender)) for l in leads}, "template"


def _template(lead: dict, sender: dict) -> dict:
    contact = lead.get("contact") or {}
    first = (contact.get("name") or "there").split()[0]
    role = lead["jobs"][0]["title"] if lead["jobs"] else "an engineering role"
    hook = f"saw {lead['name']} is hiring for {role}"
    if lead.get("funding_label"):
        hook += f" after your {lead['funding_label']}"

    if sender:
        name = sender.get("name", "")
        intro = f"I'm {name}" if name else "I'm an engineer"
        if sender.get("domain"):
            intro += f", looking for roles in {sender['domain']}"
        proof = ""
        if sender.get("project_name") or sender.get("project_link"):
            proof = f" Recently I built {sender.get('project_name', 'a project I am proud of')}"
            if sender.get("project_summary"):
                proof += f", {sender['project_summary'].rstrip('.')}"
            proof += "."
            if sender.get("project_link"):
                proof += f" You can see it here: {sender['project_link']}"
        sign = name.split()[0] if name else ""
        body = f"I {hook}. {intro}.{proof}"
    else:
        sign = "Priyanshu"
        body = (f"I {hook}. I'm Priyanshu, an engineer who ships end to end: I built and launched RAGKNO, "
                f"an open-source RAG platform (100+ users on day one), and built real-time data pipelines "
                f"and API integrations in my internships.")

    message = (f"Hi {first},\n\n{body}\n\n"
               f"I'd love to help {lead['name']} ship faster. Open to a 15-minute chat this week?"
               + (f"\n\n{sign}" if sign else ""))
    return {"company_id": lead["company_id"], "subject": f"{role} at {lead['name']}", "message": message}
