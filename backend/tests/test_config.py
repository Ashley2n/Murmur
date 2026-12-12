from pathlib import Path

import pytest
from pydantic import ValidationError

from murmur.config import load_settings

EXAMPLE_CONFIG = Path(__file__).parent.parent / "config.example.toml"


def write_config(tmp_path: Path, replace: str = "", with_: str = "") -> Path:
    """Copy the example config into tmp_path, optionally swapping one line."""
    text = EXAMPLE_CONFIG.read_text()
    if replace:
        assert replace in text, f"{replace!r} not found in example config"
        text = text.replace(replace, with_)
    path = tmp_path / "config.toml"
    path.write_text(text)
    return path


def test_example_config_loads(tmp_path):
    settings = load_settings(write_config(tmp_path))

    assert settings.paths.data_root == Path.home() / "Murmur-Data"
    assert settings.retry.max_attempts == 3
    assert settings.worker.poll_interval_s == 3
    assert settings.providers.get("local").model == "qwen2.5:7b-instruct"


def test_murmur_config_env_var_overrides_path(tmp_path, monkeypatch):
    monkeypatch.setenv("MURMUR_CONFIG", str(write_config(tmp_path)))

    assert load_settings().retention.audio_days == 30


def test_rejects_zero_retry_attempts(tmp_path):
    path = write_config(tmp_path, "max_attempts = 3", "max_attempts = 0")

    with pytest.raises(ValidationError, match="max_attempts"):
        load_settings(path)


@pytest.mark.parametrize(
    "synced_root",
    [
        "~/Library/CloudStorage/GoogleDrive-me/My Drive/Murmur",
        "~/Library/Mobile Documents/com~apple~CloudDocs/Murmur",
        "~/Dropbox/Murmur",
    ],
)
def test_rejects_data_root_in_synced_folder(tmp_path, synced_root):
    path = write_config(tmp_path, 'data_root = "~/Murmur-Data"', f'data_root = "{synced_root}"')

    with pytest.raises(ValidationError, match="cloud-synced"):
        load_settings(path)


def test_rejects_unknown_key(tmp_path):
    path = write_config(tmp_path, "max_attempts = 3", "max_attemps = 3")

    with pytest.raises(ValidationError, match="max_attemps"):
        load_settings(path)


def test_language_auto_becomes_none(tmp_path):
    path = write_config(tmp_path, 'language = "en"', 'language = "auto"')

    assert load_settings(path).transcription.language is None


def test_fr_prv_02_openrouter_settings_come_from_config(tmp_path):
    openrouter = load_settings(write_config(tmp_path)).providers.get("openrouter")

    assert openrouter.model == "anthropic/claude-haiku-5.5"
    assert openrouter.context_tokens == 200000
    assert openrouter.timeout_s == 120
    assert openrouter.max_output_tokens == 8000


def test_fr_prv_02_provider_timeout_and_output_cap_have_defaults(tmp_path):
    local = load_settings(write_config(tmp_path)).providers.get("local")

    assert local.timeout_s == 120
    assert local.max_output_tokens == 8000


def test_fr_prv_02_changing_model_in_config_changes_setting(tmp_path):
    path = write_config(
        tmp_path, 'model = "anthropic/claude-haiku-5.5"', 'model = "anthropic/claude-sonnet-5.5"'
    )

    assert load_settings(path).providers.get("openrouter").model == "anthropic/claude-sonnet-5.5"


@pytest.mark.parametrize(
    ("line", "field"),
    [("timeout_s = 120", "timeout_s = 0"), ("max_output_tokens = 8000", "max_output_tokens = -1")],
)
def test_fr_prv_02_rejects_non_positive_timeout_or_output_cap(tmp_path, line, field):
    path = write_config(tmp_path, line, field)
    settings = load_settings(path)

    with pytest.raises(ValidationError, match=field.split(" ")[0]):
        settings.providers.get("openrouter")


def test_missing_provider_section_raises_key_error(tmp_path):
    settings = load_settings(write_config(tmp_path))

    with pytest.raises(KeyError, match="nope"):
        settings.providers.get("nope")
