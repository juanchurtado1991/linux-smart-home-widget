import os

from smarthome import config


def test_missing_or_broken_config_is_empty(config_dir):
    assert config.load_config() == {"selected": []}
    config_dir.mkdir()
    with open(config.CONFIG_FILE, "w") as f:
        f.write("{not json")
    assert config.load_config() == {"selected": []}


def test_config_is_private_even_if_it_was_not():
    config.save_config({"selected": []})
    os.chmod(config.CONFIG_FILE, 0o644)
    config.save_config({"selected": []})
    assert os.stat(config.CONFIG_FILE).st_mode & 0o777 == 0o600


def test_update_host_changes_every_channel_of_one_device_only():
    config.save_config({"selected": [
        {"id": "wall_1", "physical_id": "wall", "host": "old"},
        {"id": "wall_2", "physical_id": "wall", "host": "old"},
        {"id": "plug", "host": "other"},
    ]})
    config.update_host("wall", "new")
    assert [d["host"] for d in config.load_config()["selected"]] == ["new", "new", "other"]
