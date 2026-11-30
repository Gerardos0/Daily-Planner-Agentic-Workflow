"""Connector interface + manager that degrades gracefully when a source fails."""
from __future__ import annotations

from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout
from typing import Dict, List, Tuple


class Connector(ABC):
    name: str = "connector"

    @abstractmethod
    def fetch(self, date: str, now_min: int) -> list:
        """Return a list of pydantic models (CalendarEvent / Task / Email / Notification)."""


class SimulatedTimeout(Connector):
    """Wraps a connector and makes it time out. Used to demonstrate Failure Case B on demand."""

    def __init__(self, inner: Connector):
        self.inner, self.name = inner, inner.name

    def fetch(self, date, now_min):
        raise TimeoutError(f"{self.name} connector timed out (simulated)")


def gather(connectors: Dict[str, Connector], date: str, now_min: int, timeout_s: float = 5.0) -> Tuple[Dict[str, list], List[str]]:
    """Fetch all sources independently. A failing source is skipped with a visible warning."""
    results: Dict[str, list] = {k: [] for k in connectors}
    warnings: List[str] = []
    ex = ThreadPoolExecutor(max_workers=max(1, len(connectors)))
    futures = {k: ex.submit(c.fetch, date, now_min) for k, c in connectors.items()}
    for key, fut in futures.items():
        try:
            results[key] = fut.result(timeout=timeout_s)
        except FutTimeout:
            warnings.append(f"{key} source timed out and was skipped; plan generated without it.")
        except Exception as exc:  # noqa: BLE001 - any connector error must degrade, not crash
            warnings.append(f"{key} source unavailable ({type(exc).__name__}: {exc}); skipped.")
    ex.shutdown(wait=False, cancel_futures=True)
    return results, warnings
