"""Load and validate Murmur's settings from ~/Murmur-Data/config.toml."""

import os
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

DEFAULT_CONFIG_PATH = Path("~/Murmur-Data/config.toml")

# NFR-05: API keys live only in the macOS Keychain, under this service with the provider name as account.
KEYCHAIN_SERVICE = "murmur"

# Folders that sync to the cloud. Confidential data must never live under these (FR-CONF-03).
SYNCED_FOLDER_MARKERS = (
    "Library/CloudStorage",
    "Library/Mobile Documents",
    "Google Drive",
    "GoogleDrive",
    "Dropbox",
    "OneDrive",
    "iCloud",
)


class Section(BaseModel):
    # Reject unknown keys so a typo in config.toml fails loudly instead of being ignored.
    model_config = ConfigDict(extra="forbid")


class PathsConfig(Section):
    vault: Path
    vault_meetings_subdir: str = "02-Areas/Meetings"
    data_root: Path = Path("~/Murmur-Data")
    # Optional until Google Drive for Desktop is set up; the watcher skips them when unset.
    synced_inbox: Path | None = None
    drive_clients_root: Path | None = None

    @field_validator("vault", "data_root", "synced_inbox", "drive_clients_root")
    @classmethod
    def expand_home(cls, value: Path | None) -> Path | None:
        return value.expanduser() if value is not None else None

    @field_validator("data_root")
    @classmethod
    def data_root_not_synced(cls, value: Path) -> Path:
        resolved = str(value.resolve())
        for marker in SYNCED_FOLDER_MARKERS:
            if marker in resolved:
                raise ValueError(
                    f"data_root {value} is inside a cloud-synced folder ({marker}); "
                    "confidential recordings must stay local"
                )
        return value


class TranscriptionConfig(Section):
    model: str = "mlx-community/whisper-large-v3-turbo"
    # "auto" lets Whisper detect the language; it's stored as None.
    language: str | None = "en"

    @field_validator("language")
    @classmethod
    def auto_means_none(cls, value: str | None) -> str | None:
        return None if value == "auto" else value


class ProviderConfig(Section):
    model: str | None = None
    context_tokens: int = Field(gt=0)
    enabled: bool = True
    # FR-PRV-02: read timeout per request and the reply token cap both live in config, not code.
    timeout_s: float = Field(default=120, gt=0)
    max_output_tokens: int = Field(default=8000, gt=0)


class ProvidersConfig(Section):
    # Each provider ([providers.openrouter], [providers.local], ...) lands in an extra field.
    model_config = ConfigDict(extra="allow")

    default: str = "openrouter"
    fallback_order: list[str] = []

    def get(self, name: str) -> ProviderConfig:
        raw = (self.model_extra or {}).get(name)
        if raw is None:
            raise KeyError(f"No [providers.{name}] section in config.toml")
        return ProviderConfig.model_validate(raw)


class RetryConfig(Section):
    max_attempts: int = Field(default=3, ge=1)
    base_delay_s: float = Field(default=2, ge=0)


class RetentionConfig(Section):
    audio_days: int = Field(default=30, ge=1)


class WorkerConfig(Section):
    poll_interval_s: float = Field(default=3, gt=0)
    stable_seconds: float = Field(default=5, ge=0)
    waiting_retry_minutes: float = Field(default=10, gt=0)
    notifications: bool = True


class UIConfig(Section):
    consent_banner: bool = True


class Settings(Section):
    clients: list[str] = []
    paths: PathsConfig
    transcription: TranscriptionConfig = TranscriptionConfig()
    providers: ProvidersConfig = ProvidersConfig()
    retry: RetryConfig = RetryConfig()
    retention: RetentionConfig = RetentionConfig()
    worker: WorkerConfig = WorkerConfig()
    ui: UIConfig = UIConfig()


def config_path() -> Path:
    """The MURMUR_CONFIG env var wins (handy for tests); otherwise ~/Murmur-Data/config.toml."""
    return Path(os.environ.get("MURMUR_CONFIG", DEFAULT_CONFIG_PATH)).expanduser()


def load_settings(path: Path | None = None) -> Settings:
    path = path or config_path()
    with path.open("rb") as f:
        data = tomllib.load(f)
    return Settings.model_validate(data)
