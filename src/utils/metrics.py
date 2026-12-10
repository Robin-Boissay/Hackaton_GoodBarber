"""Suivi des durées d'exécution, sources et interventions humaines pour la synthèse jury."""

from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Iterator

from src.models.blueprint import GenerationMetrics
from src.models.collected import CollectedBundle


class MetricsTracker:
    def __init__(self) -> None:
        self._start_global = time.perf_counter()
        self.metrics = GenerationMetrics()

    @contextmanager
    def step(self, step_name: str) -> Iterator[None]:
        t0 = time.perf_counter()
        try:
            yield
        finally:
            elapsed = round(time.perf_counter() - t0, 3)
            self.metrics.duration_by_step_sec[step_name] = elapsed

    def record_bundle_sources(self, bundle: CollectedBundle) -> None:
        discovered: list[str] = []
        succeeded: list[str] = []
        failed: list[str] = []
        for s in bundle.sources:
            if s.url not in discovered:
                discovered.append(s.url)
            if s.status == "ok" and s.url not in succeeded:
                succeeded.append(s.url)
            elif s.status == "failed" and s.url not in failed:
                failed.append(s.url)
        self.metrics.sources_discovered = discovered
        self.metrics.sources_succeeded = succeeded
        self.metrics.sources_failed = failed

    def add_human_intervention(self, description: str) -> None:
        if description.strip():
            self.metrics.human_interventions.append(description.strip())

    def finalize(self) -> GenerationMetrics:
        self.metrics.total_duration_sec = round(time.perf_counter() - self._start_global, 3)
        return self.metrics
