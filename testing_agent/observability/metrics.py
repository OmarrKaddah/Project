import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional


@dataclass
class MetricsStore:
    path: Path

    def __post_init__(self) -> None:
        self._cache: list[dict[str, Any]] = []
        if self.path.exists():
            try:
                for line in self.path.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        self._cache.append(json.loads(line))
            except Exception:
                self._cache = []

    def reset_session(self, session_id: str) -> None:
        self._cache = [row for row in self._cache if row.get("session_id") != session_id]
        self._flush_all()

    def log_iteration(
        self,
        *,
        session_id: str,
        phase: str,
        duration_ms: float,
        tokens_in: int,
        tokens_out: int,
        model: Optional[str],
    ) -> None:
        row = {
            "ts": time.time(),
            "session_id": session_id,
            "phase": phase,
            "duration_ms": float(duration_ms),
            "tokens_in": int(tokens_in or 0),
            "tokens_out": int(tokens_out or 0),
            "tokens_total": int((tokens_in or 0) + (tokens_out or 0)),
            "model": model,
        }
        self._cache.append(row)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def summary(self, session_id: Optional[str] = None) -> Dict[str, Any]:
        rows = [r for r in self._cache if (session_id is None or r.get("session_id") == session_id)]
        if not rows:
            return {"iterations": 0, "avg_response_time_ms": None, "avg_tokens_total": None, "recent": []}

        durations = [
            float(r.get("duration_ms", 0.0) or 0.0)
            for r in rows
            if r.get("phase") and float(r.get("duration_ms", 0.0) or 0.0) > 0.0
        ]
        totals = [int(r.get("tokens_total", 0) or 0) for r in rows]
        avg_rt = (sum(durations) / len(durations)) if durations else None
        avg_tokens = sum(totals) / max(len(totals), 1)
        recent = [
            {
                "phase": r.get("phase"),
                "duration_ms": r.get("duration_ms"),
                "tokens_total": r.get("tokens_total"),
                "model": r.get("model"),
            }
            for r in rows[-20:]
        ]
        return {"iterations": len(rows), "avg_response_time_ms": avg_rt, "avg_tokens_total": avg_tokens, "recent": recent}

    def _flush_all(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as f:
            for row in self._cache:
                f.write(json.dumps(row) + "\n")
