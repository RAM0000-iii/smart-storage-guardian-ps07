"""Smart Storage Guardian — FastAPI Backend, SQLite WAL Database & Integration Layer.

Uses lazy attribute loading (`__getattr__`) so invoking submodules via `python -m backend.<mod>`
or `uvicorn backend.main:app` never triggers eager import side effects or runpy warnings.
"""

from __future__ import annotations

from typing import Any

__all__ = ["__version__", "create_app"]
__version__ = "1.0.0"


def __getattr__(name: str) -> Any:
    if name == "create_app":
        from backend.main import create_app

        return create_app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
