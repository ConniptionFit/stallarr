"""Entry point: `python -m stallarr`."""

from __future__ import annotations

import shutil
import sqlite3
import sys
import time
from pathlib import Path

import uvicorn

from . import config as config_module
from .logging_setup import setup


def backup(target: str) -> int:
    """Copy config.json and a consistent snapshot of the database into `target`.

    Safe while stallarr runs: the database goes through sqlite's own backup API,
    which is what a plain file copy of a WAL database is not (K-13).
    """
    from . import db

    dest = Path(target) / time.strftime("stallarr-backup-%Y%m%d-%H%M%S")
    dest.mkdir(parents=True, exist_ok=False)
    if config_module.CONFIG_PATH.exists():
        shutil.copy2(config_module.CONFIG_PATH, dest / "config.json")
        dest.joinpath("config.json").chmod(0o600)
    if db.DB_PATH.exists():
        source = sqlite3.connect(f"file:{db.DB_PATH}?mode=ro", uri=True, timeout=30)
        try:
            out = sqlite3.connect(dest / "stallarr.db")
            try:
                source.backup(out)
            finally:
                out.close()
        finally:
            source.close()
    print(f"backup written to {dest}")
    return 0


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "backup":
        if len(sys.argv) != 3:
            print("usage: python -m stallarr backup <directory>", file=sys.stderr)
            raise SystemExit(2)
        raise SystemExit(backup(sys.argv[2]))
    cfg = config_module.load()
    setup(cfg.log_level)
    uvicorn.run(
        "stallarr.main:app",
        host=cfg.web.host,
        port=cfg.web.port,
        log_config=None,
        access_log=False,
    )


if __name__ == "__main__":
    main()
