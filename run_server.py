"""Production entry point — runs the web UI (which also serves the admin dashboard at /admin)."""

import asyncio
import inspect
import logging
import os
import sys

import uvicorn
from loguru import logger

from config import Config, load_config
from interfaces.web.auth import is_auth_required
from log_scrubbing import LOGURU_DIAGNOSE_ENABLED, scrub_log_record

_LOG_FORMAT = (
    "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
    "<level>{level: <8}</level> | "
    "<cyan>{name}</cyan> | "
    "session=<yellow>{extra[session_id]}</yellow> | "
    "{message}"
)


class _InterceptHandler(logging.Handler):
    """Route stdlib logging (uvicorn, ...) through loguru."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level: str | int = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        # Attribute the message to the code that called stdlib logging, not to this handler.
        frame, depth = inspect.currentframe(), 0
        while frame and (depth == 0 or frame.f_code.co_filename == logging.__file__):
            frame = frame.f_back
            depth += 1
        log_message = record.getMessage()
        try:
            logger.opt(depth=depth, exception=record.exc_info).log(level, log_message)
        except Exception as exc:
            sys.stderr.write(
                f"_InterceptHandler: loguru failed ({type(exc).__name__}: {exc}). "
                f"Original: [{record.levelname}] {record.name}: {record.getMessage()}\n"
            )


logger.configure(
    handlers=[
        {
            "sink": sys.stdout,
            "format": _LOG_FORMAT,
            "level": "DEBUG",
            "colorize": True,
            "diagnose": LOGURU_DIAGNOSE_ENABLED,
        },
    ],
    extra={"session_id": "-"},
    patcher=scrub_log_record,
)
logging.basicConfig(handlers=[_InterceptHandler()], level=0, force=True)


def _run_migrations() -> None:
    """Apply pending Alembic migrations before starting."""
    from alembic.config import main as alembic_main

    logger.info("Running database migrations...")
    alembic_main(argv=["upgrade", "head"])
    logger.info("Migrations complete.")


def require_admin_auth_on_fly(cfg: Config) -> None:
    """Refuse to boot a Fly deploy without beta auth: the admin API is gated by the account admin role."""
    if os.getenv("FLY_APP_NAME") and not is_auth_required(cfg):
        sys.exit("BETA_AUTH_REQUIRED must be true on Fly: without it the admin API under /admin is open to anyone.")


async def main() -> None:
    cfg = load_config()
    require_admin_auth_on_fly(cfg)
    try:
        # ``log_config=None`` leaves uvicorn's logs to the loguru sink above.
        server_config = uvicorn.Config(
            "interfaces.web.app:app", host="0.0.0.0", port=cfg.web_port, log_config=None, access_log=False
        )
        logger.info("Booting web UI on :{}.", cfg.web_port)
        await uvicorn.Server(server_config).serve()
    except Exception:
        logger.exception("Fatal error in main loop")
        raise


if __name__ == "__main__":
    _run_migrations()
    asyncio.run(main())
