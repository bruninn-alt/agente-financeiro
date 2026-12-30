import logging
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Raiz do projeto (pasta que contém "app", "alembic", "data"...)
BASE_DIR = Path(__file__).resolve().parents[2]

SQLITE_PREFIX = "sqlite:///"
logger = logging.getLogger(__name__)

GEMINI_TIMEOUT_DEFAULT = 20
GEMINI_RPM_DEFAULT = 10


class Settings(BaseSettings):
    app_name: str = "Agente Financeiro"
    app_env: str = "development"
    debug: bool = True
    database_url: str = f"{SQLITE_PREFIX}./data/agente_financeiro.db"
    gemini_api_key: str = Field(default="", repr=False)
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_timeout_seconds: float = Field(default=GEMINI_TIMEOUT_DEFAULT, gt=0, le=60)
    gemini_max_attempts: int = Field(default=3, ge=1, le=4)
    gemini_requests_per_minute: int = Field(default=GEMINI_RPM_DEFAULT, ge=1, le=60)
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_verify_token: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_graph_api_version: str = "v27.0"
    whatsapp_http_timeout_seconds: float = Field(default=10, gt=0, le=30)
    whatsapp_messages_per_minute: int = Field(default=10, ge=1, le=60)
    default_timezone: str = "America/Sao_Paulo"
    # Chave de acesso da API (header X-API-Key). Obrigatória fora do ambiente de desenvolvimento.
    api_key: str = Field(default="", repr=False)

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,
    )

    @classmethod
    def settings_customise_sources(
        cls, settings_cls, init_settings, env_settings, dotenv_settings, file_secret_settings,
    ):
        def environment_sources():
            environment = env_settings()
            file_values = dotenv_settings()
            conflicts = sorted(
                name for name in settings_cls.model_fields
                if name in environment and name in file_values and environment[name] != file_values[name]
            )
            if conflicts:
                logger.warning(
                    "Variáveis de processo prevalecem sobre o .env para: %s",
                    ", ".join(name.upper() for name in conflicts),
                )
            return {**file_values, **environment}

        return init_settings, environment_sources, file_secret_settings

    @field_validator("database_url")
    @classmethod
    def _resolve_sqlite_path(cls, value: str) -> str:
        """Transforma caminhos SQLite relativos em absolutos (a partir da raiz do projeto).

        Assim o banco é sempre o mesmo arquivo, não importa de qual pasta o
        comando foi executado (VS Code, terminal, pytest...).
        """
        if not value.startswith(SQLITE_PREFIX):
            return value
        raw_path = value[len(SQLITE_PREFIX):]
        if raw_path in ("", ":memory:"):
            return value
        path = Path(raw_path)
        if not path.is_absolute():
            path = (BASE_DIR / path).resolve()
        return f"{SQLITE_PREFIX}{path.as_posix()}"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def sqlite_file(self) -> Path | None:
        """Caminho do arquivo .db (ou None se não for SQLite em arquivo)."""
        if not self.is_sqlite:
            return None
        raw_path = self.database_url[len(SQLITE_PREFIX):]
        if raw_path in ("", ":memory:"):
            return None
        return Path(raw_path)


settings = Settings()
