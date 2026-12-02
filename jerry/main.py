"""Entry point: `python -m jerry.main` or the `jerry-api` console script."""

from __future__ import annotations

import logging

import uvicorn

from .api import create_app
from .config import Settings


def run_api() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings.from_env()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    run_api()
