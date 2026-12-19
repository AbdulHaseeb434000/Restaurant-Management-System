from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg2://postgres:postgres@localhost:5432/restaurant"
    secret_key: str = "change-me-in-production"
    access_token_expire_minutes: int = 60 * 12
    cors_origins: str = "http://localhost:3111,http://127.0.0.1:3111"
    seed_demo_data: bool = True
    # Business timezone: used for "today" and for grouping sales by day/hour in reports
    timezone: str = "Asia/Karachi"
    admin_username: str = "admin"
    admin_password: str = "admin123"
    # Automatic backups: written to backup_dir every backup_interval_hours (0 = off), newest backup_keep kept
    backup_dir: str = "backups"
    backup_interval_hours: float = 24
    backup_keep: int = 14
    # AI Business Analyst (read-only agent). Leave OPENAI_API_KEY empty to switch it off.
    openai_api_key: str = ""
    analyst_model: str = "gpt-5-mini"
    # Another OpenAI-compatible provider (e.g. DeepSeek: https://api.deepseek.com). Empty = OpenAI.
    openai_base_url: str = ""
    # "responses" (OpenAI's default API) or "chat_completions" (what most other providers offer).
    # Empty = chat_completions when OPENAI_BASE_URL is set, otherwise responses.
    analyst_api: str = ""
    # Calculation sandbox for the analyst (pandas in a locked container). Empty URL = tool switched off.
    sandbox_url: str = ""
    sandbox_token: str = ""
    sandbox_timeout_seconds: float = 20
    # AI morning brief scheduler (the time is set on the Settings screen). False = only manual refreshes.
    insights_scheduler: bool = True
    # Loss Prevention nightly scan and the kitchen delay monitor (every minute). False = only on demand
    # (the Alerts screen and the KDS still check kitchen delays whenever they load).
    monitor_scheduler: bool = True
    # Customer ordering over WhatsApp (Meta WhatsApp Cloud API). Off unless all four are set; see README.
    whatsapp_access_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_verify_token: str = ""  # any secret string you also type into Meta's webhook settings
    whatsapp_app_secret: str = ""  # the Meta app's secret, used to check each webhook's signature
    whatsapp_api_version: str = "v21.0"


settings = Settings()
