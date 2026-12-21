from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.settings import Settings

REQUIRED = {
    "ENV": "test",
    "DATABASE_URL": "postgresql+asyncpg://u:hunter2@db/x",
    "REDIS_URL": "redis://r",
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
