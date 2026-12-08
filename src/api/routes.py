import time
from typing import Optional
from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel, Field
from src.db.aws_ledger import (
    append_ledger_entry,
    compute_payload_hash,
    get_latest_task_status,
)
from src.services.circuit_breaker import is_task_resolved
from src.core.config import get_settings
from src.api.adapters.slack_adapter import SlackAdapter
from src.api.adapters.teams_adapter import TeamsAdapter
from src.api.adapters.whatsapp_adapter import WhatsappAdapter
from src.api.adapters.telegram_adapter import TelegramAdapter
from src.api.adapters.discord_adapter import DiscordAdapter

settings = get_settings()
router = APIRouter()


class TaskSubmissionRequest(BaseModel):
    """Payload to register a high-risk AI agent action for HITL approval."""
    task_id: Optional[str] = None
    agent_name: str = Field(default="Autonomous_Agent", min_length=1)
    action: str = Field(min_length=1)
    payload: dict = Field(default_factory=dict)
    channel: str = Field(default="console")


class InterlockVerifyRequest(BaseModel):
    """Payload to verify against the immutable ledger's SHA-256 hash."""
    payload: dict

adapters = {
    "slack": SlackAdapter(),
    "teams": TeamsAdapter(),
    "whatsapp": WhatsappAdapter(),
    "telegram": TelegramAdapter(),
    "discord": DiscordAdapter()
}

@router.get("/health")
async def health():
    """Simple API health check endpoint."""
    return {"status": "online", "gateway": "CogniHelm v1.0"}

@router.get("/v1/webhooks/{platform}-callback")
async def handle_webhook_verification(platform: str, request: Request):
    """Handles incoming subscription verification challenges (e.g. GET from WhatsApp)."""
    adapter = adapters.get(platform.lower())
    if not adapter:
        raise HTTPException(status_code=404, detail=f"Platform adapter '{platform}' not found")
        
    response = await adapter.handle_verification(request)
    if response:
        return response
            
    return {"status": "ignored"}

@router.post("/v1/webhooks/{platform}-callback")
async def handle_webhook_callback(platform: str, request: Request):
    """Handles incoming human decisions from Slack or MS Teams with signature verification and a Circuit Breaker."""
    adapter = adapters.get(platform.lower())
    if not adapter:
        raise HTTPException(status_code=404, detail=f"Platform adapter '{platform}' not found")

    # Enforce platform-specific cryptographic signature verification
    if not await adapter.verify_signature(request):
        raise HTTPException(status_code=401, detail="Unauthorized: Signature verification failed")

    # Extract standard payload properties via the selected adapter
    extracted = await adapter.extract_payload(request)
    if extracted.get("ping"):
        return {"type": 1}

    task_id = extracted.get("task_id")
    status = extracted.get("status")
    user_name = extracted.get("user_name", "Auditor")
    user_id = extracted.get("user_id")
    response_url = extracted.get("response_url")

    if not task_id or not status:
        return {"status": "ignored"}

    # --- LINEARITY CHECK (Circuit Breaker) ---
    if is_task_resolved(task_id):
        if response_url:
            await adapter.send_response_update(
                response_url,
                f"🔒 *LOCKED:* Task `{task_id}` has already been resolved."
            )
        return {"status": "locked", "task_id": task_id}

    # Retrieve the payload_hash from the initial PENDING entry
    pending_record = get_latest_task_status(task_id)
    payload_hash = pending_record.get("payload_hash") if pending_record else None

    # Append the decision to the ledger
    append_ledger_entry(
        task_id=task_id,
        status=status,
        metadata={
            "platform": platform,
            "auditor": user_name,
            "auditor_id": user_id
        },
        payload_hash=payload_hash
    )

    # Perform platform-specific response actions
    if response_url:
        emoji = "✅" if status == "APPROVED" else "❌"
        await adapter.send_response_update(
            response_url,
            f"{emoji} *Action {status}* by @{user_name}\nTask ID: `{task_id}`"
        )

    return {"status": "processed", "task_id": task_id, "decision": status}

@router.get("/v1/task/{task_id}/status")
async def check_task_status(task_id: str):
    """Polling endpoint for agents to check authorization status."""
    record = get_latest_task_status(task_id)
    if not record:
        return {"status": "NOT_FOUND"}
        
    response_data = {
        "task_id": task_id,
        "status": record.get("status"),
        "timestamp": record.get("timestamp"),
        "metadata": record.get("metadata"),
        "payload_hash": record.get("payload_hash")
    }
    if record.get("status") == "APPROVED":
        response_data["authorized_at"] = record.get("timestamp")
    elif record.get("status") == "REJECTED":
        response_data["denied_at"] = record.get("timestamp")
    return response_data


@router.post("/v1/tasks")
async def submit_task(req: TaskSubmissionRequest):
    """Registers a high-risk AI action as PENDING with a SHA-256 payload hash."""
    task_id = req.task_id or f"TASK#{int(time.time() * 1000)}"
    if is_task_resolved(task_id):
        raise HTTPException(
            status_code=409,
            detail=f"Task '{task_id}' is already resolved and locked by Circuit Breaker.",
        )

    payload_hash = compute_payload_hash(req.payload)
    append_ledger_entry(
        task_id=task_id,
        status="PENDING",
        metadata={
            "agent": req.agent_name,
            "action": req.action,
            "channel": req.channel,
            "details": req.payload,
        },
        payload_hash=payload_hash,
    )
    return {
        "status": "PENDING",
        "task_id": task_id,
        "payload_hash": payload_hash,
        "message": "Action paused awaiting human authorization.",
    }


@router.post("/v1/task/{task_id}/verify-interlock")
async def verify_payload_interlock(task_id: str, req: InterlockVerifyRequest):
    """Verifies that the execution payload matches the immutable ledger SHA-256 hash."""
    record = get_latest_task_status(task_id)
    if not record:
        raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found")

    expected_hash = record.get("payload_hash")
    actual_hash = compute_payload_hash(req.payload)
    verified = bool(expected_hash and actual_hash == expected_hash)

    return {
        "task_id": task_id,
        "status": record.get("status"),
        "verified": verified,
        "expected_hash": expected_hash,
        "actual_hash": actual_hash,
        "reason": (
            "Payload integrity guaranteed. Safe to execute."
            if verified
            else "Payload hash mismatch! Semantic drift or tampering detected."
        ),
    }
