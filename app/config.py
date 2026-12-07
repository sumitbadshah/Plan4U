from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    secret_key: str = "change-me"
    database_url: str = "sqlite:///./studyplanner.db"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    app_timezone: str = "Asia/Kolkata"


settings = Settings()
