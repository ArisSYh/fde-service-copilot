from __future__ import annotations

import json
import threading
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional


class AuditLog:
    """Append-only, JSONL audit trail. File-backed when a path is supplied."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path
        self._recent: Deque[Dict[str, Any]] = deque(maxlen=200)
        self._lock = threading.Lock()

    def write(self, record: Dict[str, Any]) -> Dict[str, Any]:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            **record,
        }
        with self._lock:
            self._recent.append(entry)
            if self.path is not None:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def recent(self, limit: int = 20) -> List[Dict[str, Any]]:
        entries = list(self._recent)
        return entries[-max(1, limit) :]
