from functools import lru_cache
from typing import Literal, Optional

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Faber后端中控配置信息，从.env或者环境变量中加载数据"""

    # 项目基础配置
    env: str = "development"
    log_level: str = "INFO"
    app_config_filepath: str = "config.yaml"

    # 认证配置
    auth_secret_key: str = "change-me-in-production"
    auth_algorithm: str = "HS256"
    auth_access_token_expire_minutes: int = 60 * 24 * 7
    allow_public_signup: bool | None = None
    allow_mcp_stdio: bool | None = None

    # 数据库相关配置
    sqlalchemy_database_uri: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/faber"

    # Redis缓存配置
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_db: int = 0
    redis_password: str | None = None

    # OSS阿里云对象存储配置
    oss_access_key_id: str = ""
    oss_access_key_secret: str = ""
    oss_endpoint: str = ""
    oss_bucket: str = ""
    oss_domain: str = ""

    # Cos腾讯云对象存储配置
    cos_secret_id: str = ""
    cos_secret_key: str = ""
    cos_region: str = ""
    cos_scheme: str = "https"
    cos_bucket: str = ""
    cos_domain: str = ""
    file_storage_backend: Literal["cos", "local"] = "cos"
    local_storage_dir: str = "data/files"

    # Sandbox配置
    sandbox_address: Optional[str] = None
    sandbox_image: Optional[str] = None
    sandbox_name_prefix: Optional[str] = None
    sandbox_ttl_minutes: Optional[int] = 60
    sandbox_network: Optional[str] = None
    sandbox_chrome_args: Optional[str] = ""
    sandbox_https_proxy: Optional[str] = None
    sandbox_http_proxy: Optional[str] = None
    sandbox_no_proxy: Optional[str] = None

    # LLM 配置（覆盖 config.yaml 中的 llm_config，占位值不落盘）
    llm_base_url: Optional[str] = None
    llm_api_key: Optional[str] = None
    llm_model_name: Optional[str] = None
    llm_temperature: Optional[float] = None
    llm_max_tokens: Optional[int] = None

    # 使用pydantic v2的写法来完成环境变量信息的告知
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    @property
    def is_production(self) -> bool:
        return self.env.lower() == "production"

    @property
    def public_signup_allowed(self) -> bool:
        if self.allow_public_signup is not None:
            return self.allow_public_signup
        return not self.is_production

    @property
    def mcp_stdio_allowed(self) -> bool:
        if self.allow_mcp_stdio is not None:
            return self.allow_mcp_stdio
        return not self.is_production

    @model_validator(mode="after")
    def require_production_secret(self):
        if self.is_production and len(self.auth_secret_key.encode()) < 32:
            raise ValueError("AUTH_SECRET_KEY must be at least 32 bytes in production")
        return self


@lru_cache()
def get_settings() -> Settings:
    """获取当前Faber项目的配置信息，并对内容进行缓存，避免重复读取"""
    settings = Settings()
    return settings
