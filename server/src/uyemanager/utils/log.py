import logging
import logging.handlers
import sys
from pathlib import Path

import structlog
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from uyemanager.utils.misc import (
    find_project_root,
)


class LogConfig(BaseSettings):
    """Logging settings, configurable via UYECAT_LOG_* env vars."""

    level: int = logging.INFO
    console_level: int = logging.DEBUG
    file_level: int = logging.INFO
    dir: Path = find_project_root() / "logs"
    file_name: str = "uyecat.log"
    file_max_bytes: int = 4 * 1024 * 1024
    file_backup_count: int = 5
    use_json_formatter: bool = False

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="UYECAT_LOG_",
        # `UYECAT_LOG_DIR=""` in `.env.example` means the default, not the current directory.
        env_ignore_empty=True,
        extra="ignore",
        case_sensitive=False,
    )

    @field_validator("level", "console_level", "file_level", mode="before")
    @classmethod
    def _validate_log_level(cls, value: str | int) -> int:
        """Accept log level as a string name (e.g. 'DEBUG') or an integer."""
        if isinstance(value, str):
            level_name = value.upper()
            level = logging.getLevelName(level_name)
            if isinstance(level, int):
                return level
            raise ValueError(f"Invalid log level: {value}")
        if isinstance(value, int):
            return value
        raise TypeError(f"Log level must be a string or int, not {type(value)}")


def show_http_logs(*, shown: bool) -> None:
    """Let the HTTP libraries log like everything else, or only their warnings.

    They write an INFO line per request, which buries our own and rotates them out of the file.
    """
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.NOTSET if shown else logging.WARNING)


def setup_logging(config: LogConfig | None = None) -> None:
    """Configure structlog and stdlib logging.

    Structlog is wired through stdlib so that both first-party loggers
    (``structlog.get_logger()``) and third-party stdlib loggers share the
    same handler chain.  The file handler always emits JSON; the console
    handler emits colourised output by default or JSON when
    ``use_json_formatter`` is ``True``.
    """
    if config is None:
        config = LogConfig()

    logs_dir_path = config.dir.resolve()
    logs_dir_path.mkdir(parents=True, exist_ok=True)
    log_file_path = logs_dir_path / config.file_name

    # Processors applied to every log record (structlog and foreign stdlib).
    shared_processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    console_renderer: structlog.types.Processor = (
        structlog.processors.JSONRenderer()
        if config.use_json_formatter
        else structlog.dev.ConsoleRenderer()
    )

    # File handler always writes JSON for structured log analysis.
    file_formatter = structlog.stdlib.ProcessorFormatter(
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.JSONRenderer(),
        ],
        foreign_pre_chain=shared_processors,
    )
    console_formatter = structlog.stdlib.ProcessorFormatter(
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            console_renderer,
        ],
        foreign_pre_chain=shared_processors,
    )

    root_logger = logging.getLogger()
    root_logger.setLevel(config.level)

    existing_types = {type(h) for h in root_logger.handlers}

    if logging.handlers.RotatingFileHandler not in existing_types:
        fh = logging.handlers.RotatingFileHandler(
            filename=log_file_path,
            maxBytes=config.file_max_bytes,
            backupCount=config.file_backup_count,
        )
        fh.setLevel(config.file_level or config.level)
        fh.setFormatter(file_formatter)
        root_logger.addHandler(fh)

    if logging.StreamHandler not in existing_types:
        sh = logging.StreamHandler(sys.stderr)
        sh.setLevel(config.console_level or config.level)
        sh.setFormatter(console_formatter)
        root_logger.addHandler(sh)

    show_http_logs(shown=config.level <= logging.DEBUG)

    structlog.configure(
        processors=[*shared_processors, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )


# Ensure structlog never writes to stdout before setup_logging() is called.
# setup_logging() will fully reconfigure this with stdlib integration.
structlog.configure(
    logger_factory=structlog.PrintLoggerFactory(sys.stderr),
    wrapper_class=structlog.stdlib.BoundLogger,
    cache_logger_on_first_use=False,
)
