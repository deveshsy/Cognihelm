from fastapi import Request
from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey
from src.api.adapters.base import WebhookAdapter
from src.core.config import get_settings


class DiscordAdapter(WebhookAdapter):
    """
    Discord Message Component Webhook Adapter.
    Verifies Ed25519 signatures and extracts interactive button decisions.
    """

    async def verify_signature(self, request: Request) -> bool:
        """Verifies Discord Ed25519 signature using X-Signature-Ed25519 and X-Signature-Timestamp."""
        settings = get_settings()
        signature = request.headers.get("X-Signature-Ed25519")
        timestamp = request.headers.get("X-Signature-Timestamp")
        public_key_hex = settings.discord_public_key

        if not signature or not timestamp or not public_key_hex:
            print("SECURITY WARNING: Missing Discord signature, timestamp, or public key.")
            return False

        try:
            body = await request.body()
            verify_key = VerifyKey(bytes.fromhex(public_key_hex))
            verify_key.verify(timestamp.encode("utf-8") + body, bytes.fromhex(signature))
            return True
        except (BadSignatureError, ValueError) as e:
            print(f"SECURITY ALERT: Invalid Discord Ed25519 signature: {e}")
            return False

    async def extract_payload(self, request: Request) -> dict:
        try:
            payload = await request.json()
        except Exception as e:
            print(f"ERROR: Failed to parse Discord JSON payload: {e}")
            return {}

        # Discord URL verification PING (type 1)
        if payload.get("type") == 1:
            return {"ping": True}

        # Discord interactions check (type 3 corresponds to Message Components like buttons)
        if payload.get("type") != 3:
            return {}

        data_obj = payload.get("data", {})
        custom_id = data_obj.get("custom_id")  # Expected format: "approve_TASK-ID" or "reject_TASK-ID"
        if not custom_id:
            return {}

        try:
            decision, task_id = custom_id.split("_", 1)
        except ValueError:
            return {}

        status = "APPROVED" if decision.lower() in ["approve", "approved", "hitl_approve"] else "REJECTED"

        # Determine user details (inside guild member block, or fallback to direct user block)
        member = payload.get("member", {})
        user = member.get("user", {}) or payload.get("user", {})
        user_name = user.get("username", "Discord Auditor")
        user_id = user.get("id", "discord-user-id")

        return {
            "task_id": task_id,
            "status": status,
            "user_name": user_name,
            "user_id": user_id,
            "response_url": None,
        }
