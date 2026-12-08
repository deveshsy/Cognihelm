import decimal
import hashlib
import hmac
import json
import os
import time
import urllib.parse
import httpx
import jwt
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from nacl.signing import SigningKey
from pydantic import BaseModel, Field
from src.core.config import get_settings
from src.db.aws_ledger import list_recent_entries

app = FastAPI(title="CogniHelm Enterprise Compliance Console")


class DemoTaskRequest(BaseModel):
    agent_name: str = "Finance_AI_Agent"
    action: str = "execute_wire_transfer"
    payload: dict = Field(default_factory=dict)
    channel: str = "slack"


class DemoDecisionRequest(BaseModel):
    task_id: str
    platform: str = "slack"
    decision: str = "APPROVED"
    auditor: str = "Compliance Officer"


class DemoInterlockRequest(BaseModel):
    task_id: str
    payload: dict


def convert_decimals(obj):
    """Recursively converts DynamoDB Decimal objects to standard float or int for JSON serialization."""
    if isinstance(obj, list):
        return [convert_decimals(i) for i in obj]
    elif isinstance(obj, dict):
        return {k: convert_decimals(v) for k, v in obj.items()}
    elif isinstance(obj, decimal.Decimal):
        return int(obj) if obj % 1 == 0 else float(obj)
    return obj


@app.get("/", response_class=HTMLResponse)
async def get_dashboard():
    """Serves the main single-page Tailwind compliance dashboard."""
    html_path = os.path.join(os.path.dirname(__file__), "templates", "dashboard.html")
    if not os.path.exists(html_path):
        raise HTTPException(status_code=404, detail="Dashboard template not found")

    try:
        with open(html_path, "r", encoding="utf-8") as f:
            content = f.read()
        return HTMLResponse(content=content)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to read dashboard template: {str(e)}")


@app.get("/api/logs")
async def get_logs():
    """Fetches the 50 most recent ledger entries from the audit trail."""
    try:
        items = list_recent_entries(limit=50)
        return convert_decimals(items)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database query failed: {str(e)}")


@app.get("/api/stats")
async def get_stats():
    """Returns summary compliance counts across the recent audit stream."""
    try:
        items = convert_decimals(list_recent_entries(limit=500))
        counts = {"total": len(items), "approved": 0, "rejected": 0, "pending": 0}
        for item in items:
            status = (item.get("status") or "PENDING").upper()
            if status == "APPROVED":
                counts["approved"] += 1
            elif status == "REJECTED":
                counts["rejected"] += 1
            else:
                counts["pending"] += 1
        return counts
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Stats query failed: {str(e)}")


@app.post("/api/demo/submit-task")
async def demo_submit_task(req: DemoTaskRequest):
    """Proxies a simulated AI agent action request to the CogniHelm Gateway."""
    settings = get_settings()
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(
                f"{settings.gateway_url}/v1/tasks",
                json=req.model_dump(),
            )
        if resp.status_code >= 400:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        return resp.json()
    except httpx.RequestError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Cannot reach CogniHelm Gateway at {settings.gateway_url}: {e}",
        )


@app.post("/api/demo/send-decision")
async def demo_send_decision(req: DemoDecisionRequest):
    """Signs and dispatches a real platform-specific webhook callback to the Gateway."""
    settings = get_settings()
    platform = req.platform.lower()
    action_word = "approve" if req.decision.upper() == "APPROVED" else "reject"
    callback_url = f"{settings.gateway_url}/v1/webhooks/{platform}-callback"

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            if platform == "slack":
                slack_payload = {
                    "actions": [
                        {
                            "action_id": "hitl_approve" if action_word == "approve" else "hitl_reject",
                            "value": f"{action_word}_{req.task_id}",
                        }
                    ],
                    "user": {"name": req.auditor, "id": "U_DEMO_01"},
                }
                form_data = {"payload": json.dumps(slack_payload)}
                raw_body = urllib.parse.urlencode(form_data)
                ts = str(int(time.time()))
                sig = "v0=" + hmac.new(
                    settings.slack_signing_secret.encode("utf-8"),
                    f"v0:{ts}:{raw_body}".encode("utf-8"),
                    hashlib.sha256,
                ).hexdigest()
                resp = await client.post(
                    callback_url,
                    data=form_data,
                    headers={"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": sig},
                )
            elif platform == "teams":
                token = jwt.encode(
                    {"aud": settings.microsoft_app_id or "demo", "exp": int(time.time()) + 300},
                    "demo-teams-secret",
                    algorithm="HS256",
                )
                resp = await client.post(
                    callback_url,
                    json={
                        "value": {"task_id": req.task_id, "action": action_word},
                        "from": {"name": req.auditor, "id": "teams-demo-01"},
                    },
                    headers={"Authorization": f"Bearer {token}"},
                )
            elif platform == "whatsapp":
                body_bytes = json.dumps(
                    {
                        "entry": [
                            {
                                "changes": [
                                    {
                                        "value": {
                                            "messages": [
                                                {
                                                    "from": "+15550199",
                                                    "interactive": {
                                                        "button_reply": {"id": f"{action_word}_{req.task_id}"}
                                                    },
                                                }
                                            ]
                                        }
                                    }
                                ]
                            }
                        ]
                    }
                ).encode("utf-8")
                secret = settings.whatsapp_app_secret or settings.whatsapp_verify_token or "whatsapp-app-secret"
                sig = "sha256=" + hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
                resp = await client.post(
                    callback_url,
                    content=body_bytes,
                    headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
                )
            elif platform == "telegram":
                resp = await client.post(
                    callback_url,
                    json={
                        "callback_query": {
                            "id": "demo_cb_1",
                            "data": f"{action_word}_{req.task_id}",
                            "from": {"id": 9001, "username": req.auditor},
                        }
                    },
                    headers={"X-Telegram-Bot-Api-Secret-Token": settings.telegram_bot_token or ""},
                )
            elif platform == "discord":
                body_bytes = json.dumps(
                    {
                        "type": 3,
                        "data": {"custom_id": f"{action_word}_{req.task_id}"},
                        "member": {"user": {"username": req.auditor, "id": "discord-demo-01"}},
                    }
                ).encode("utf-8")
                ts = str(int(time.time()))
                sk = SigningKey(hashlib.sha256(b"cognihelm-demo-discord").digest())
                signed = sk.sign(ts.encode("utf-8") + body_bytes)
                resp = await client.post(
                    callback_url,
                    content=body_bytes,
                    headers={
                        "Content-Type": "application/json",
                        "X-Signature-Ed25519": signed.signature.hex(),
                        "X-Signature-Timestamp": ts,
                    },
                )
            else:
                raise HTTPException(status_code=400, detail=f"Unsupported platform '{platform}'")

        return {"gateway_status": resp.status_code, **resp.json()}
    except httpx.RequestError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Cannot reach CogniHelm Gateway at {settings.gateway_url}: {e}",
        )


@app.post("/api/demo/verify-interlock")
async def demo_verify_interlock(req: DemoInterlockRequest):
    """Proxies a SHA-256 payload interlock verification check to the Gateway."""
    settings = get_settings()
    encoded_id = urllib.parse.quote(req.task_id, safe="")
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(
                f"{settings.gateway_url}/v1/task/{encoded_id}/verify-interlock",
                json={"payload": req.payload},
            )
        if resp.status_code >= 400:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        return resp.json()
    except httpx.RequestError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Cannot reach CogniHelm Gateway at {settings.gateway_url}: {e}",
        )
