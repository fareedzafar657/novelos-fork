"""A throwaway SQLite data dir for suites that touch the server's database, restored on exit."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager

_KEYS = (
    "NOVEL_OS_DATA_DIR",
    "NOVEL_OS_LOCAL_ONLY",
    "NOVEL_OS_PASSWORD",
    "NOVEL_OS_DATABASE_URL",
    "NOVEL_OS_TEST_DATABASE_URL",
    "PYTHON_DOTENV_DISABLED",
)


@contextmanager
def isolated_data_dir(prefix: str = "novelos-eval-") -> Iterator[str]:
    saved = {k: os.environ.get(k) for k in _KEYS}
    with tempfile.TemporaryDirectory(prefix=prefix) as path:
        try:
            os.environ.update(NOVEL_OS_DATA_DIR=path, NOVEL_OS_LOCAL_ONLY="0", PYTHON_DOTENV_DISABLED="1")
            for key in ("NOVEL_OS_PASSWORD", "NOVEL_OS_DATABASE_URL", "NOVEL_OS_TEST_DATABASE_URL"):
                os.environ.pop(key, None)
            from server.db import reset_engine

            reset_engine()
            try:
                yield path
            finally:
                reset_engine()
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
