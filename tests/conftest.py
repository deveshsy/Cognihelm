import hashlib
import os
import tempfile
import pytest
from nacl.signing import SigningKey

# Use an isolated temporary SQLite ledger for the test suite
_test_db_file = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_test_db_file.close()

_discord_sk = SigningKey(hashlib.sha256(b"cognihelm-test-discord").digest())

os.environ["ENVIRONMENT"] = "test"
os.environ["USE_LOCAL_LEDGER"] = "true"
os.environ["LOCAL_LEDGER_PATH"] = _test_db_file.name
os.environ["SLACK_SIGNING_SECRET"] = "test_secret"
os.environ["WHATSAPP_VERIFY_TOKEN"] = "test_token"
os.environ["WHATSAPP_APP_SECRET"] = "test_whatsapp_secret"
os.environ["TELEGRAM_BOT_TOKEN"] = "test_telegram_token"
os.environ["DISCORD_PUBLIC_KEY"] = _discord_sk.verify_key.encode().hex()
os.environ["DYNAMODB_TABLE_NAME"] = "CogniHelm-Test"
os.environ["PORT"] = "8000"

from fastapi.testclient import TestClient
from src.core.config import get_settings
from src.main import app
from src.console import app as console_app

get_settings.cache_clear()


@pytest.fixture
def client():
    """FastAPI Gateway TestClient instance fixture."""
    with TestClient(app) as c:
        yield c


@pytest.fixture
def console_client():
    """FastAPI Compliance Console TestClient instance fixture."""
    with TestClient(console_app) as c:
        yield c
