"""Cache TTL léger (mémoire + disque) pour réduire la latence et protéger les quotas multi-utilisateurs."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Optional

DEFAULT_CACHE_DIR = Path("output/.cache")


class TTLCache:
    def __init__(self, cache_dir: Path = DEFAULT_CACHE_DIR, enabled: bool = True) -> None:
        self.cache_dir = cache_dir
        self.enabled = enabled
        self._mem: dict[str, tuple[float, Any]] = {}

    def _key_hash(self, namespace: str, key: str) -> str:
        raw = f"{namespace}:{key.strip().lower()}".encode("utf-8")
        return hashlib.sha256(raw).hexdigest()[:24]

    def get(self, namespace: str, key: str) -> Optional[Any]:
        if not self.enabled:
            return None
        h = self._key_hash(namespace, key)
        now = time.time()

        # 1. Mémoire
        if h in self._mem:
            exp, val = self._mem[h]
            if now < exp:
                return val
            del self._mem[h]

        # 2. Disque
        path = self.cache_dir / f"{h}.json"
        if path.exists():
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                if now < float(payload.get("expires_at", 0)):
                    self._mem[h] = (float(payload["expires_at"]), payload["value"])
                    return payload["value"]
                path.unlink(missing_ok=True)
            except Exception:
                return None
        return None

    def set(self, namespace: str, key: str, value: Any, ttl_seconds: int = 3600) -> None:
        if not self.enabled:
            return
        h = self._key_hash(namespace, key)
        exp = time.time() + ttl_seconds
        self._mem[h] = (exp, value)
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            path = self.cache_dir / f"{h}.json"
            path.write_text(
                json.dumps({"expires_at": exp, "value": value}, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception:
            pass
