import time


def test_health_endpoint(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "online"


def test_submit_task_and_interlock_and_circuit_breaker(client):
    """End-to-end Phase 1 test: submit PENDING task -> verify interlock -> approve -> circuit breaker lock."""
    task_id = f"PHASE1-TEST-{int(time.time() * 1000)}"
    payload = {"amount": 45000, "currency": "USD", "destination": "Acct_A"}

    # 1. Submit task
    res = client.post(
        "/v1/tasks",
        json={
            "task_id": task_id,
            "agent_name": "Finance_Bot",
            "action": "wire_transfer",
            "payload": payload,
            "channel": "telegram",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "PENDING"
    assert body["task_id"] == task_id
    assert len(body["payload_hash"]) == 64

    # 2. Check status endpoint
    status_res = client.get(f"/v1/task/{task_id}/status")
    assert status_res.status_code == 200
    assert status_res.json()["status"] == "PENDING"

    # 3. Verify interlock with original payload (should pass)
    verify_ok = client.post(
        f"/v1/task/{task_id}/verify-interlock",
        json={"payload": payload},
    )
    assert verify_ok.status_code == 200
    assert verify_ok.json()["verified"] is True

    # 4. Verify interlock with tampered payload (should fail)
    verify_tampered = client.post(
        f"/v1/task/{task_id}/verify-interlock",
        json={"payload": {"amount": 95000, "currency": "USD", "destination": "Acct_A"}},
    )
    assert verify_tampered.status_code == 200
    assert verify_tampered.json()["verified"] is False

    # 5. Approve via Telegram webhook (real local ledger write)
    cb_res = client.post(
        "/v1/webhooks/telegram-callback",
        json={
            "callback_query": {
                "id": "cb_1",
                "data": f"approve_{task_id}",
                "from": {"id": 101, "username": "lead_auditor"},
            }
        },
        headers={"X-Telegram-Bot-Api-Secret-Token": "test_telegram_token"},
    )
    assert cb_res.status_code == 200
    assert cb_res.json()["status"] == "processed"
    assert cb_res.json()["decision"] == "APPROVED"

    # 6. Second callback must be blocked by Circuit Breaker
    cb_dup = client.post(
        "/v1/webhooks/telegram-callback",
        json={
            "callback_query": {
                "id": "cb_2",
                "data": f"reject_{task_id}",
                "from": {"id": 102, "username": "attacker"},
            }
        },
        headers={"X-Telegram-Bot-Api-Secret-Token": "test_telegram_token"},
    )
    assert cb_dup.status_code == 200
    assert cb_dup.json()["status"] == "locked"

    # 7. Resubmitting the resolved task_id to POST /v1/tasks must return 409 Conflict
    resubmit = client.post(
        "/v1/tasks",
        json={"task_id": task_id, "agent_name": "Finance_Bot", "action": "wire_transfer", "payload": payload},
    )
    assert resubmit.status_code == 409
