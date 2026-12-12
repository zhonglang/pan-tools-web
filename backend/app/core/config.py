from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://pan:pan@localhost:5432/pan"
    jwt_secret: str
    jwt_ttl_seconds: int = 604800
    cookie_secure: bool = False
    admin_email: str
    admin_password: str
    auto_create_tables: bool = False
    cookie_fernet_key: str
    upload_max_bytes: int = 4 * 1024**3
    log_level: str = "INFO"
    doubao_api_key: str = ""
    doubao_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    doubao_model: str = ""
    doubao_web_search: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()
