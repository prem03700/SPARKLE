"""Execution Engine settings. Separate from core settings so this module owns its own knobs."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class ExecutionSettings(BaseSettings):
    data_dir: Path = Path("./data/execution")
    max_concurrent: int = 4

    model_config = SettingsConfigDict(env_prefix="SPARKLE_EXEC_", env_file=".env", extra="ignore")
