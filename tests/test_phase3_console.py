import decimal
from src.console import convert_decimals


def test_convert_decimals():
    sample = {"int_val": decimal.Decimal("10"), "float_val": decimal.Decimal("10.5"), "nested": [decimal.Decimal("2")]}
    converted = convert_decimals(sample)
    assert converted == {"int_val": 10, "float_val": 10.5, "nested": [2]}
    assert isinstance(converted["int_val"], int)
    assert isinstance(converted["float_val"], float)


def test_console_dashboard_html(console_client):
    res = console_client.get("/")
    assert res.status_code == 200
    assert "CogniHelm" in res.text
    assert "Live HITL Demo Sandbox" in res.text
    assert "EU AI Act Article 12" in res.text


def test_console_logs_and_stats_endpoints(client, console_client):
    # Create a task in the shared test SQLite ledger via Gateway
    client.post(
        "/v1/tasks",
        json={
            "task_id": "CONSOLE-TEST-01",
            "agent_name": "HR_Bot",
            "action": "revoke_access",
            "payload": {"user": "alice"},
        },
    )

    logs_res = console_client.get("/api/logs")
    assert logs_res.status_code == 200
    logs = logs_res.json()
    assert any(entry["task_id"] == "CONSOLE-TEST-01" for entry in logs)

    stats_res = console_client.get("/api/stats")
    assert stats_res.status_code == 200
    stats = stats_res.json()
    assert stats["total"] >= 1
    assert "approved" in stats and "rejected" in stats and "pending" in stats
