from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "SPARKLE Gen 4"
    environment: str = "development"
    api_bind_host: str = "127.0.0.1"
    api_bind_port: int = 8000
    database_url: str = "sqlite:///./data/sparkle.db"
    allowed_origins: list[str] = [
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:8000",
        "http://localhost:8000",
    ]
    allowed_hosts: list[str] = ["127.0.0.1", "localhost", "testserver"]

    model_config = SettingsConfigDict(env_prefix="SPARKLE_", env_file=".env", extra="ignore")

    def ensure_data_directory(self) -> None:
        if self.database_url.startswith("sqlite:///./"):
            relative_path = self.database_url.removeprefix("sqlite:///./")
            Path(relative_path).parent.mkdir(parents=True, exist_ok=True)


settings = Settings()
