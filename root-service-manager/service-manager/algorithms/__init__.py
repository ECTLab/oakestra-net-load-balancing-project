"""One class/file per algorithm, operating on existing routing dictionaries."""
from abc import ABC, abstractmethod
from importlib import import_module
from inspect import isabstract
from pkgutil import iter_modules
from threading import RLock
import logging
import os


class Algorithm(ABC):
    name = ""

    @abstractmethod
    def run(self, payload: dict) -> dict:
        """Return a routing payload; implementations protect their own state."""


_registry = {}
_lock = RLock()
_active = None


def register(implementation):
    """Register a concrete class with a unique name; usable as a decorator."""
    if not isinstance(implementation, type) or not issubclass(implementation, Algorithm):
        raise TypeError("An algorithm must extend Algorithm")
    name = implementation.name
    if not isinstance(name, str) or not name or name != name.strip() or isabstract(implementation):
        raise ValueError("An algorithm needs a unique name and a run method")
    with _lock:
        if name in _registry:
            raise ValueError(f"Algorithm already registered: {name}")
        _registry[name] = implementation
    return implementation


def names():
    with _lock:
        return sorted(_registry)


def create(name):
    with _lock:
        implementation = _registry.get(name)
    if implementation is None:
        raise ValueError(f"Unknown algorithm: {name}; available: {', '.join(names())}")
    return implementation()


def initialize(app, environment_variable):
    """Select once at startup and reuse the instance for subsequent messages."""
    global _active
    instance = create(os.environ.get(environment_variable, "passthrough"))
    with _lock:
        _active = instance
    app.extensions["load_balancing_algorithm"] = instance
    logging.getLogger(__name__).info("Load balancing algorithm: %s", instance.name)
    return instance


def current():
    global _active
    with _lock:
        if _active is None:
            _active = create("passthrough")
        return _active


def run(payload):
    if not isinstance(payload, dict):
        raise TypeError("Algorithm input must be a dictionary")
    result = current().run(payload)
    if not isinstance(result, dict):
        raise TypeError("Algorithm output must be a dictionary")
    return result


# A new module in this package registers its class; no second list is edited.
for _module in sorted(iter_modules(__path__), key=lambda item: item.name):
    if not _module.name.startswith("_"):
        import_module(f"{__name__}.{_module.name}")
