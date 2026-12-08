import hashlib
import json
import sqlite3
import time
from typing import Optional
import boto3
from boto3.dynamodb.conditions import Key
from src.core.config import get_settings


def compute_payload_hash(payload: dict) -> str:
    """Computes a deterministic SHA-256 hash of a JSON-serializable payload."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _get_dynamo_table():
    settings = get_settings()
    kwargs = {
        "region_name": settings.aws_region,
        "aws_access_key_id": settings.aws_access_key_id,
        "aws_secret_access_key": settings.aws_secret_access_key,
    }
    if settings.dynamodb_endpoint_url:
        kwargs["endpoint_url"] = settings.dynamodb_endpoint_url
    dynamodb = boto3.resource("dynamodb", **kwargs)
    return dynamodb.Table(settings.dynamodb_table_name)


def _get_sqlite_conn() -> sqlite3.Connection:
    settings = get_settings()
    conn = sqlite3.connect(settings.local_ledger_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            timestamp INTEGER NOT NULL,
            status TEXT NOT NULL,
            payload_hash TEXT,
            metadata TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_ledger_task_ts ON ledger (task_id, timestamp DESC)"
    )
    conn.commit()
    return conn


# Keep module-level `table` attribute for backward compatibility with DynamoDB callers
_initial_settings = get_settings()
table = None if _initial_settings.use_local_ledger else _get_dynamo_table()


def get_latest_task_status(task_id: str) -> Optional[dict]:
    """Retrieves the most recent ledger entry for a specific task."""
    settings = get_settings()
    if settings.use_local_ledger:
        conn = _get_sqlite_conn()
        try:
            row = conn.execute(
                """
                SELECT task_id, timestamp, status, payload_hash, metadata
                FROM ledger
                WHERE task_id = ?
                ORDER BY timestamp DESC, id DESC
                LIMIT 1
                """,
                (task_id,),
            ).fetchone()
            if not row:
                return None
            item = {
                "task_id": row["task_id"],
                "timestamp": row["timestamp"],
                "status": row["status"],
                "metadata": json.loads(row["metadata"]),
            }
            if row["payload_hash"]:
                item["payload_hash"] = row["payload_hash"]
            return item
        finally:
            conn.close()

    dynamo_table = table or _get_dynamo_table()
    response = dynamo_table.query(
        KeyConditionExpression=Key("task_id").eq(task_id),
        ScanIndexForward=False,
        Limit=1,
    )
    items = response.get("Items", [])
    return items[0] if items else None


def append_ledger_entry(
    task_id: str, status: str, metadata: dict, payload_hash: Optional[str] = None
):
    """Writes an immutable, timestamped record to the ledger."""
    settings = get_settings()
    timestamp = int(time.time() * 1000)

    if settings.use_local_ledger:
        conn = _get_sqlite_conn()
        try:
            conn.execute(
                """
                INSERT INTO ledger (task_id, timestamp, status, payload_hash, metadata)
                VALUES (?, ?, ?, ?, ?)
                """,
                (task_id, timestamp, status, payload_hash, json.dumps(metadata or {})),
            )
            conn.commit()
            return {"task_id": task_id, "timestamp": timestamp, "status": status}
        finally:
            conn.close()

    item = {
        "task_id": task_id,
        "timestamp": timestamp,
        "status": status,
        "metadata": metadata,
    }
    if payload_hash:
        item["payload_hash"] = payload_hash
    dynamo_table = table or _get_dynamo_table()
    return dynamo_table.put_item(Item=item)


def list_recent_entries(limit: int = 50) -> list[dict]:
    """Fetches the most recent ledger entries (newest first)."""
    settings = get_settings()
    if settings.use_local_ledger:
        conn = _get_sqlite_conn()
        try:
            rows = conn.execute(
                """
                SELECT task_id, timestamp, status, payload_hash, metadata
                FROM ledger
                ORDER BY timestamp DESC, id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            results = []
            for row in rows:
                entry = {
                    "task_id": row["task_id"],
                    "timestamp": row["timestamp"],
                    "status": row["status"],
                    "metadata": json.loads(row["metadata"]),
                }
                if row["payload_hash"]:
                    entry["payload_hash"] = row["payload_hash"]
                results.append(entry)
            return results
        finally:
            conn.close()

    dynamo_table = table or _get_dynamo_table()
    response = dynamo_table.scan()
    items = response.get("Items", [])
    items.sort(key=lambda x: x.get("timestamp", 0), reverse=True)
    return items[:limit]
