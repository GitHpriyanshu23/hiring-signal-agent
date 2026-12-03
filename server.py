"""HTTP API + static UI for the Hiring Signal Agent.

    .venv/bin/uvicorn server:app --port 8000
"""

import json
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.responses import PlainTextResponse, StreamingResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from agent.crustdata import CreditsExhausted, CrustdataError  # noqa: E402
from agent.export import push_to_n8n, to_csv  # noqa: E402
from agent.llm import llm_label  # noqa: E402
from agent.pipeline import run  # noqa: E402

app = FastAPI(title="Hiring Signal Agent")


class RunRequest(BaseModel):
    query: str
    fresh: bool = False
    sender: dict | None = None  # name, domain, project_name, project_link, project_summary


class ExportRequest(BaseModel):
    query: str
    leads: list[dict]


@app.get("/api/status")
def status():
    import os
    return {"llm": llm_label() or None, "n8n": bool(os.environ.get("N8N_WEBHOOK_URL", "").strip())}


@app.post("/api/run")
def run_agent(req: RunRequest):
    """Streams newline-delimited JSON: progress steps, then the result."""
    if not req.query.strip():
        raise HTTPException(400, "query is empty")

    def events():
        try:
            for ev in run(req.query, use_cache=not req.fresh, sender=req.sender):
                yield json.dumps(ev) + "\n"
        except CreditsExhausted as exc:
            yield json.dumps({"type": "error", "code": "credits", "message": str(exc)}) + "\n"
        except CrustdataError as exc:
            yield json.dumps({"type": "error", "message": str(exc)}) + "\n"
        except Exception as exc:  # surface anything else to the UI instead of a dead stream
            yield json.dumps({"type": "error", "message": f"{type(exc).__name__}: {exc}"}) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson")


@app.post("/api/export/csv")
def export_csv(req: ExportRequest):
    return PlainTextResponse(to_csv(req.leads), media_type="text/csv",
                             headers={"Content-Disposition": 'attachment; filename="hiring-signals.csv"'})


@app.post("/api/export/n8n")
def export_n8n(req: ExportRequest):
    try:
        return push_to_n8n(req.query, req.leads)
    except Exception as exc:
        raise HTTPException(502, str(exc))


# Local: web/dist (npm run build). Vercel: the build writes the UI to public/, which its CDN serves.
for dist in (Path(__file__).parent / "web" / "dist", Path(__file__).parent / "public"):
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="ui")
        break
