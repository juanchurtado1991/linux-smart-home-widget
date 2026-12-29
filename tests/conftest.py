import pytest

from smarthome import config


@pytest.fixture(autouse=True)
def config_dir(tmp_path, monkeypatch):
    """Every test gets its own empty config folder."""
    folder = tmp_path / "config"
    monkeypatch.setattr(config, "CONFIG_DIR", str(folder))
    for name in ("CONFIG_FILE", "WINDOW_STATE_FILE", "TUYA_CREDENTIALS_FILE", "TAPO_CREDENTIALS_FILE"):
        monkeypatch.setattr(config, name, str(folder / f"{name.lower()}.json"))
    return folder
