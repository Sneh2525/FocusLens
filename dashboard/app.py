"""
Local dashboard (report 3.1: "displays every finding... organized by
work session"). Run with:
    uvicorn dashboard.app:app --host 127.0.0.1 --port 8765
"""
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

import database
from importance_scoring import classify_priority

PRIORITY_LABELS = {
    "action": "Action needed",
    "review": "Review",
    "fyi": "For your information",
}
PRIORITY_ORDER = ("action", "review", "fyi")


def initialize_storage():
    """Create or migrate the local database before serving dashboard routes."""
    database.init_db()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    initialize_storage()
    yield


app = FastAPI(title="FocusLens Dashboard", lifespan=lifespan)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


@app.get("/", response_class=HTMLResponse)
def dashboard_home(request: Request):
    findings = database.get_dashboard_findings()
    selected_app = request.query_params.get("app", "all")
    selected_priority = request.query_params.get("priority", "all")
    selected_period = request.query_params.get("period", "all")

    app_names = sorted({finding.get("app_name") or "Unknown app" for finding in findings})
    if selected_app != "all" and selected_app not in app_names:
        selected_app = "all"
    if selected_priority not in ("all", *PRIORITY_ORDER):
        selected_priority = "all"
    if selected_period not in ("all", "today", "week"):
        selected_period = "all"

    now = datetime.now(timezone.utc).astimezone()
    period_start = None
    if selected_period == "today":
        period_start = datetime.combine(
            now.date(), datetime.min.time(), tzinfo=now.tzinfo
        ).timestamp()
    elif selected_period == "week":
        period_start = (now - timedelta(days=7)).timestamp()

    filtered_findings = []
    for finding in findings:
        finding["app_name"] = finding.get("app_name") or "Unknown app"
        finding["priority"] = classify_priority(
            finding.get("importance") or 0.0,
            finding.get("urgency") or 0.0,
        )
        finding["priority_label"] = PRIORITY_LABELS[finding["priority"]]
        created_at = finding.get("created_at") or 0
        created = datetime.fromtimestamp(created_at, tz=timezone.utc).astimezone()
        finding["created_label"] = created.strftime("%b %d, %I:%M %p")
        finding["created_iso"] = created.isoformat()

        if selected_app != "all" and finding["app_name"] != selected_app:
            continue
        if selected_priority != "all" and finding["priority"] != selected_priority:
            continue
        if period_start is not None and created_at < period_start:
            continue
        filtered_findings.append(finding)

    findings_by_app = defaultdict(list)
    for finding in filtered_findings:
        findings_by_app[finding["app_name"]].append(finding)

    app_groups = []
    for app_name, app_findings in sorted(findings_by_app.items()):
        priority_groups = []
        for priority in PRIORITY_ORDER:
            priority_findings = [
                finding for finding in app_findings
                if finding["priority"] == priority
            ]
            if priority_findings:
                priority_groups.append({
                    "key": priority,
                    "label": PRIORITY_LABELS[priority],
                    "findings": priority_findings,
                })
        app_groups.append({
            "name": app_name,
            "count": len(app_findings),
            "priorities": priority_groups,
        })

    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "app_groups": app_groups,
            "app_names": app_names,
            "priority_labels": PRIORITY_LABELS,
            "selected_app": selected_app,
            "selected_priority": selected_priority,
            "selected_period": selected_period,
            "finding_count": len(filtered_findings),
        },
    )


@app.get("/api/sessions")
def api_sessions():
    return database.get_dashboard_data()
