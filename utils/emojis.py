"""Compatibility facade for older cogs that import this module as ``E``."""
from vision.emojis import E as _REGISTRY

E = _REGISTRY


def __getattr__(name: str) -> str:
    if name in _REGISTRY:
        return _REGISTRY[name]
    raise AttributeError(f"Unknown Zorwyn emoji key: {name}")


__all__ = ["E"]
