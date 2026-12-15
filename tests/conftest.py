from __future__ import annotations

import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from service_copilot.agent import CopilotAgent  # noqa: E402
from service_copilot.audit import AuditLog  # noqa: E402
from service_copilot.config import Settings  # noqa: E402
from service_copilot.kb import KnowledgeBase  # noqa: E402
from service_copilot.tools import ToolService  # noqa: E402


@pytest.fixture(scope="session")
def settings() -> Settings:
    base = Settings.from_env()
    return replace(
        base,
        business_date=date(2026, 12, 14),
        llm_base_url="",
        llm_api_key="",
        llm_model="",
        planner="rules",
    )


@pytest.fixture(scope="session")
def kb(settings: Settings) -> KnowledgeBase:
    return KnowledgeBase.from_dir(settings.data_dir / "kb")


@pytest.fixture
def tools(settings: Settings) -> ToolService:
    return ToolService(settings.data_dir, settings.business_date)


@pytest.fixture
def make_agent(settings: Settings, kb: KnowledgeBase):
    def _make(**overrides):
        tools = ToolService(settings.data_dir, settings.business_date)
        options = {
            "llm": None,
            "planner_mode": "rules",
            "policy_enabled": True,
            "retrieval_gate": True,
            "audit": AuditLog(None),
        }
        options.update(overrides)
        return CopilotAgent(settings, tools, kb, **options)

    return _make
