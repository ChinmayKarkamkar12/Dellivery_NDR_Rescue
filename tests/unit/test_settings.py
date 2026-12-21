from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from app.core.settings import Settings

REQUIRED = {
    "ENV": "test",
    "DATABASE_URL": "postgresql+asyncpg://u:hunter2@db/x",
    "REDIS_URL": "redis://r",
    "PII_ENCRYPTION_KEY": Fernet.generate_key().decode(),
    "PII_HASH_KEY": "h" * 32,
}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)  # no .env file here
    for key, value in REQUIRED.items():
        monkeypatch.setenv(key, value)


def test_loads_from_env() -> None:
    settings = Settings()
    assert settings.env == "test"
    assert settings.database_url.get_secret_value() == REQUIRED["DATABASE_URL"]


@pytest.mark.parametrize("key", REQUIRED)
@pytest.mark.parametrize("blank", [True, False])
def test_missing_required_key_fails_without_leaking_secrets(
    monkeypatch: pytest.MonkeyPatch, key: str, blank: bool
) -> None:
    if blank:
        monkeypatch.setenv(key, "")
    else:
        monkeypatch.delenv(key)
    with pytest.raises(ValidationError) as error:
        Settings()
    assert key.lower() in str(error.value)
    assert "hunter2" not in str(error.value)


def test_secrets_hidden_in_repr() -> None:
    assert "hunter2" not in repr(Settings())


@pytest.mark.parametrize(
    ("key", "weak"), [("PII_ENCRYPTION_KEY", "weak-secret"), ("PII_HASH_KEY", "weak-secret")]
)
def test_weak_keys_are_rejected_without_being_shown(
    monkeypatch: pytest.MonkeyPatch, key: str, weak: str
) -> None:
    monkeypatch.setenv(key, weak)
    with pytest.raises(ValidationError) as error:
        Settings()
    assert key.lower() in str(error.value)
    assert weak not in str(error.value)


def example_keys() -> dict[str, str]:
    lines = (Path(__file__).parents[2] / ".env.example").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if line.startswith("PII_"))


@pytest.mark.parametrize("env", ["staging", "production"])
@pytest.mark.parametrize("key", ["PII_ENCRYPTION_KEY", "PII_HASH_KEY"])
def test_committed_keys_are_refused_when_deployed(
    monkeypatch: pytest.MonkeyPatch, env: str, key: str
) -> None:
    monkeypatch.setenv("ENV", env)
    assert Settings().env == env  # real keys are fine
    monkeypatch.setenv(key, example_keys()[key])
    with pytest.raises(ValidationError, match="LOCAL ONLY"):
        Settings()


def test_committed_keys_work_locally(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "local")
    for key, value in example_keys().items():
        monkeypatch.setenv(key, value)
    assert Settings().env == "local"
