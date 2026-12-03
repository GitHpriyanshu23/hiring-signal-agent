import { useEffect, useRef, useState } from "react";

const EXAMPLES = [
  { title: "AI startups in India", meta: "Seed – Series B · AI engineers", query: "Seed to Series B AI startups in India hiring AI engineers" },
  { title: "LLM teams in the US", meta: "Series A · LLM engineers", query: "Series A startups in the United States hiring LLM engineers" },
];

const STEPS = [
  { key: "plan", label: "Understand request", api: "LLM planner" },
  { key: "jobs", label: "Find live hiring signals", api: "POST /job/search" },
  { key: "companies", label: "Profile hiring companies", api: "POST /company/search" },
  { key: "people", label: "Find founders & CTOs", api: "POST /person/search" },
  { key: "outreach", label: "Write personal outreach", api: "LLM writer" },
];

const EMPTY_SENDER = { name: "", domain: "", project_name: "", project_link: "", project_summary: "" };

function loadSender() {
  try {
    return { ...EMPTY_SENDER, ...JSON.parse(localStorage.getItem("hsa.sender") || "{}") };
  } catch {
    return EMPTY_SENDER;
  }
}

const fmtMs = (ms) => (ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.round(ms)}ms`);

export default function App() {
  const [query, setQuery] = useState(EXAMPLES[0].query);
  const [fresh, setFresh] = useState(false);
  const [sender, setSender] = useState(loadSender);
  const setField = (k) => (e) => setSender((s) => ({ ...s, [k]: e.target.value }));
  useEffect(() => localStorage.setItem("hsa.sender", JSON.stringify(sender)), [sender]);
  const [status, setStatus] = useState({ llm: false, n8n: false });
  const [running, setRunning] = useState(false);
  const [steps, setSteps] = useState({});
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [outOfCredits, setOutOfCredits] = useState(false);
  const [toast, setToast] = useState(null);
  const startRef = useRef(0);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    fetch("/api/status").then((r) => r.json()).then(setStatus).catch(() => {});
  }, []);

  useEffect(() => {
    if (!running) return;
    const id = setInterval(() => setTick((t) => t + 1), 100);
    return () => clearInterval(id);
  }, [running]);

  const flash = (msg) => {
    setToast(msg);
    setTimeout(() => setToast(null), 2500);
  };

  async function runAgent(e) {
    e?.preventDefault();
    if (!query.trim() || running) return;
    setRunning(true);
    setSteps({});
    setResult(null);
    setError(null);
    setOutOfCredits(false);
    startRef.current = performance.now();
    try {
      const res = await fetch("/api/run", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ query, fresh, sender }),
      });
      if (!res.ok) throw new Error(await res.text());
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split("\n");
        buf = lines.pop();
        for (const line of lines) {
          if (!line.trim()) continue;
          const ev = JSON.parse(line);
          if (ev.type === "step") setSteps((s) => ({ ...s, [ev.step]: { ...s[ev.step], ...ev } }));
          else if (ev.type === "result") setResult(ev);
          else if (ev.type === "error") {
            setError(ev.message);
            setOutOfCredits(ev.code === "credits");
          }
        }
      }
    } catch (err) {
      setError(String(err.message || err));
    } finally {
      setRunning(false);
    }
  }

  async function exportCsv() {
    const res = await fetch("/api/export/csv", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ query: result.query, leads: result.leads }),
    });
    const url = URL.createObjectURL(await res.blob());
    const a = Object.assign(document.createElement("a"), { href: url, download: "hiring-signals.csv" });
    a.click();
    URL.revokeObjectURL(url);
  }

  async function exportSheet() {
    const res = await fetch("/api/export/n8n", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ query: result.query, leads: result.leads }),
    });
    const data = await res.json().catch(() => ({}));
    flash(res.ok ? `Sent ${data.rows} rows to Google Sheets via n8n` : `n8n export failed: ${data.detail}`);
  }

  const elapsed = running ? performance.now() - startRef.current : result?.elapsed_ms;
  const roles = result?.leads.reduce((n, l) => n + l.jobs.length, 0) ?? 0;
  const liveCalls = result?.api_calls.filter((c) => !c.cached).length ?? 0;

  return (
    <div className="page">
      <header className="hero">
        <div className="eyebrow">Hiring Signal Agent · built on Crustdata</div>
        <h1>Find startups that are hiring right now.</h1>
        <p className="sub">
          Describe the companies and roles you want in plain English. The agent finds live job posts, the founder or
          CTO to talk to, and writes a personal message for each one.
        </p>
      </header>

      <form className="search" onSubmit={runAgent}>
        <fieldset className="about">
          <legend>
            <span className="step-no">1</span> About you
            <span className="legend-hint">Used to personalise every message. Saved in this browser.</span>
          </legend>
          <div className="about-grid">
            <Field label="Your name" value={sender.name} onChange={setField("name")} placeholder="Priyanshu Urmaliya" />
            <Field
              label="Domain you're job hunting in"
              value={sender.domain}
              onChange={setField("domain")}
              placeholder="AI engineering, forward deployed engineering"
            />
            <Field
              label="Best project"
              value={sender.project_name}
              onChange={setField("project_name")}
              placeholder="RAGKNO"
            />
            <Field
              label="Project link"
              value={sender.project_link}
              onChange={setField("project_link")}
              placeholder="https://ragkno.com"
            />
            <Field
              wide
              label="What it does, in one line"
              optional
              value={sender.project_summary}
              onChange={setField("project_summary")}
              placeholder="Open-source RAG platform, 100+ users on launch day"
            />
          </div>
        </fieldset>

        <label className="field-label section" htmlFor="q">
          <span className="step-no">2</span> What are you looking for?
        </label>
        <textarea
          id="q"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && (e.metaKey || e.ctrlKey) && runAgent(e)}
          rows={2}
          placeholder="e.g. Seed to Series B AI startups in India hiring AI engineers"
        />

        <div className="field-label">Or start from an example</div>
        <div className="presets" role="radiogroup">
          {EXAMPLES.map((ex) => {
            const selected = query.trim() === ex.query;
            return (
              <button
                type="button"
                key={ex.query}
                role="radio"
                aria-checked={selected}
                className={`preset ${selected ? "selected" : ""}`}
                onClick={() => setQuery(ex.query)}
              >
                <span className="preset-check">{selected ? "✓" : ""}</span>
                <span>
                  <span className="preset-title">{ex.title}</span>
                  <span className="preset-meta">{ex.meta}</span>
                </span>
              </button>
            );
          })}
        </div>

        <div className="search-foot">
          <button
            type="button"
            role="switch"
            aria-checked={fresh}
            className={`toggle ${fresh ? "on" : ""}`}
            onClick={() => setFresh((f) => !f)}
          >
            <span className="toggle-track">
              <span className="toggle-knob" />
            </span>
            <span>
              <span className="toggle-title">Live data</span>
              <span className="toggle-meta">{fresh ? "Calls Crustdata now (uses credits)" : "Uses cached results when available"}</span>
            </span>
          </button>
          <button className="run" disabled={running || !query.trim()}>
            {running ? <><span className="spinner" /> Running…</> : "Find hiring signals"}
          </button>
        </div>
      </form>

      {!running && !result && !error && (
        <section className="how">
          {[
            ["1", "Live job posts", "Searches fresh roles that match your request: the hiring signal."],
            ["2", "Company context", "Funding stage, last raise, headcount and 6-month growth."],
            ["3", "The right person", "The founder or CTO, plus a short message written for them."],
          ].map(([n, t, d]) => (
            <div className="how-card" key={n}>
              <div className="how-num">{n}</div>
              <div className="how-title">{t}</div>
              <div className="how-desc">{d}</div>
            </div>
          ))}
        </section>
      )}

      {(running || result || error) && (
        <section className="pipeline">
          {STEPS.map((s, i) => {
            const st = steps[s.key];
            const state = st?.done ? "done" : st ? "active" : "idle";
            return (
              <div key={s.key} className={`stage ${state}`}>
                <div className="stage-num">{st?.done ? "✓" : i + 1}</div>
                <div className="stage-body">
                  <div className="stage-label">{s.label}</div>
                  <div className="stage-api">{s.api}</div>
                  <div className="stage-detail">{st?.detail ?? "waiting"}</div>
                </div>
              </div>
            );
          })}
        </section>
      )}

      {error && outOfCredits && (
        <div className="broke">
          <div className="broke-emoji" aria-hidden="true">🪫</div>
          <div>
            <div className="broke-title">Out of credits. Like, fully broke.</div>
            <p>{error}</p>
            <a href="https://crustdata.com" target="_blank" rel="noreferrer">Get your own free Crustdata credits ↗</a>
          </div>
        </div>
      )}
      {error && !outOfCredits && <div className="error">{error}</div>}

      {(running || result) && (
        <section className="stats">
          <Stat label="time" value={elapsed != null ? fmtMs(elapsed) : "–"} />
          <Stat label="companies hiring" value={result ? result.leads.length : "…"} />
          <Stat label="matching roles" value={result ? roles : "…"} />
          <Stat
            label="Crustdata calls"
            value={result ? result.api_calls.length : "…"}
            hint={result ? `${liveCalls} live · ${result.api_calls.length - liveCalls} cached` : ""}
          />
        </section>
      )}

      {result && (
        <>
          <details className="calls">
            <summary>Show the API calls the agent made</summary>
            {result.plan && (
              <pre className="code">{JSON.stringify(result.plan, null, 2)}</pre>
            )}
            {result.api_calls.map((c, i) => (
              <div key={i} className="call">
                <div className="call-head">
                  <span className="method">POST</span> {c.endpoint}
                  <span className="call-meta">
                    {c.results} results · {c.cached ? "cache" : fmtMs(c.ms)}
                  </span>
                </div>
                <pre className="code">{JSON.stringify(c.body.filters, null, 2)}</pre>
              </div>
            ))}
          </details>

          <div className="export">
            <span>
              {result.leads.length} companies · messages by{" "}
              {{ claude: "Claude", gemini: "Gemini", template: "template", none: "—" }[result.outreach_source] ?? result.outreach_source}
            </span>
            <div>
              <button className="btn" onClick={exportCsv}>Download CSV</button>
              {status.n8n && (
                <button className="btn" onClick={exportSheet}>
                  Send to Google Sheet
                </button>
              )}
            </div>
          </div>

          {result.leads.length === 0 && <div className="empty">No companies matched. Try a broader request.</div>}

          <section className="leads">
            {result.leads.map((lead, i) => (
              <LeadCard key={lead.company_id} lead={lead} rank={i + 1} onCopy={() => flash("Message copied")} />
            ))}
          </section>
        </>
      )}

      {toast && <div className="toast">{toast}</div>}
      <footer>Data: Crustdata API (company, job and person search) · Built by Priyanshu Urmaliya</footer>
    </div>
  );
}

function Field({ label, optional, wide, ...input }) {
  return (
    <label className={`field ${wide ? "wide" : ""}`}>
      <span className="field-name">
        {label}
        {optional && <span className="optional"> · optional</span>}
      </span>
      <input {...input} />
    </label>
  );
}

function Stat({ label, value, hint }) {
  return (
    <div className="stat">
      <div className="stat-value">{value}</div>
      <div className="stat-label">{label}</div>
      {hint && <div className="stat-hint">{hint}</div>}
    </div>
  );
}

function LeadCard({ lead, rank, onCopy }) {
  const c = lead.contact;
  const growth = lead.growth_6m;
  const copy = () => {
    navigator.clipboard.writeText(`${lead.subject ? `Subject: ${lead.subject}\n\n` : ""}${lead.message}`);
    onCopy();
  };
  return (
    <article className="lead">
      <div className="lead-top">
        <div>
          <div className="lead-name">
            <span className="rank">{rank}</span>
            {lead.website ? (
              <a href={lead.website} target="_blank" rel="noreferrer">
                {lead.name}
              </a>
            ) : (
              lead.name
            )}
          </div>
          <div className="lead-meta">
            {lead.funding_label && <span className="badge">{lead.funding_label}</span>}
            {lead.last_fundraise_date && <span>raised {lead.last_fundraise_date}</span>}
            {lead.headcount != null && <span>{lead.headcount} people</span>}
            {growth ? (
              <span className={growth > 0 ? "up" : "down"}>
                {growth > 0 ? "▲" : "▼"} {Math.abs(growth)}% in 6 mo
              </span>
            ) : null}
            {lead.hq && <span>{lead.hq.split(",").slice(-2).join(",").trim()}</span>}
          </div>
        </div>
      </div>

      <div className="lead-grid">
        <div>
          <h4>Hiring now</h4>
          <ul className="jobs">
            {lead.jobs.slice(0, 4).map((j, i) => (
              <li key={i}>
                {j.url ? (
                  <a href={j.url} target="_blank" rel="noreferrer">
                    {j.title}
                  </a>
                ) : (
                  j.title
                )}
                <span className="muted"> · {j.posted}{j.workplace ? ` · ${j.workplace}` : ""}</span>
              </li>
            ))}
          </ul>
          <h4>Talk to</h4>
          {c ? (
            <div className="contact">
              <div>
                <strong>{c.name}</strong> <span className="muted">{c.title}</span>
              </div>
              {c.linkedin && (
                <a href={c.linkedin} target="_blank" rel="noreferrer">
                  LinkedIn profile ↗
                </a>
              )}
            </div>
          ) : (
            <div className="muted">No founder or CTO found</div>
          )}
        </div>
        <div className="message">
          <div className="message-head">
            <h4>{lead.subject || "Outreach"}</h4>
            <button className="btn small" onClick={copy}>Copy</button>
          </div>
          <p>{lead.message}</p>
        </div>
      </div>
    </article>
  );
}
