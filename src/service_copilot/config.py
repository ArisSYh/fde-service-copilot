from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Dict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def load_dotenv(path: Path) -> None:
    """Load KEY=VALUE pairs without overriding the process environment."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


def _parse_date(value: str, fallback: date) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return fallback


@dataclass(frozen=True)
class Settings:
    project_root: Path
    data_dir: Path
    reports_dir: Path
    runtime_dir: Path
    web_dir: Path
    business_date: date
    tenant: str
    disclaimer: str
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_timeout: float
    planner: str
    host: str
    port: int

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_base_url and self.llm_model)

    @property
    def audit_path(self) -> Path:
        return self.runtime_dir / "audit.jsonl"

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv(PROJECT_ROOT / ".env")
        data_dir = Path(os.environ.get("COPILOT_DATA_DIR", str(PROJECT_ROOT / "data")))
        reports_dir = Path(os.environ.get("COPILOT_REPORTS_DIR", str(PROJECT_ROOT / "reports")))
        runtime_dir = Path(os.environ.get("COPILOT_RUNTIME_DIR", str(PROJECT_ROOT / "runtime")))

        meta: Dict[str, str] = {}
        meta_path = data_dir / "demo_meta.json"
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                meta = {}

        fallback_date = date.today()
        business_date = _parse_date(
            str(meta.get("business_date", "")),
            fallback_date,
        )
        business_date = _parse_date(os.environ.get("COPILOT_TODAY", ""), business_date)

        planner = os.environ.get("COPILOT_PLANNER", "rules").strip().lower()
        if planner not in {"rules", "llm"}:
            planner = "rules"

        return cls(
            project_root=PROJECT_ROOT,
            data_dir=data_dir,
            reports_dir=reports_dir,
            runtime_dir=runtime_dir,
            web_dir=Path(__file__).resolve().parent / "web",
            business_date=business_date,
            tenant=str(meta.get("tenant", "ServiceCopilot Demo")),
            disclaimer=str(meta.get("disclaimer", "演示数据均为虚构。")),
            llm_base_url=os.environ.get("LLM_BASE_URL", "").strip(),
            llm_api_key=os.environ.get("LLM_API_KEY", "").strip(),
            llm_model=os.environ.get("LLM_MODEL", "").strip(),
            llm_timeout=float(os.environ.get("LLM_TIMEOUT", "60") or "60"),
            planner=planner,
            host=os.environ.get("COPILOT_HOST", "127.0.0.1"),
            port=int(os.environ.get("COPILOT_PORT", "8000") or "8000"),
        )
