"""The one shared storage and cache used by main.py and every router.

Routers should do `from src import deps` and use `deps.storage`, so tests can
swap them with monkeypatch.setattr(deps, "storage", ...).
"""

from .cache import F1Cache
from .storage import F1Storage

storage = F1Storage()
cache = F1Cache()