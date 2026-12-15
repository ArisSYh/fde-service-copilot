from __future__ import annotations

import json
from typing import Any, Dict, Literal, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agent import CopilotAgent
from .audit import AuditLog
from .config import Settings
from .kb import KnowledgeBase
from .llm import LLMClient
from .tools import ToolService


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)


class ApprovalRequest(BaseModel):
    decision: Literal["approve", "reject"]


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    settings = settings or Settings.from_env()
    tools = ToolService(settings.data_dir, settings.business_date)
    kb = KnowledgeBase.from_dir(settings.data_dir / "kb")
    llm = LLMClient(
        settings.llm_base_url,
        settings.llm_api_key,
        settings.llm_model,
        settings.llm_timeout,
    )
    audit = AuditLog(settings.audit_path)
    agent = CopilotAgent(
        settings,
        tools,
        kb,
        llm=llm,
        planner_mode=settings.planner,
        policy_enabled=True,
        retrieval_gate=True,
        audit=audit,
    )

    app = FastAPI(
        title="ServiceCopilot",
        version="0.1.0",
        description="Guarded field-service copilot demo (fictional data).",
    )
    app.state.agent = agent
    app.state.settings = settings

    @app.get("/api/health")
    def health() -> Dict[str, Any]:
        return {"status": "ok"}

    @app.get("/api/meta")
    def meta() -> Dict[str, Any]:
        return {
            "tenant": settings.tenant,
            "disclaimer": settings.disclaimer,
            "business_date": settings.business_date.isoformat(),
            "llm": {
                "enabled": llm.enabled,
                "model": llm.model if llm.enabled else None,
            },
            "planner": agent.planner_mode,
            "counts": {
                "devices": len(tools.devices),
                "parts": len(tools.parts),
                "work_orders": len(tools.work_orders),
                "kb_chunks": len(kb.chunks),
            },
        }

    @app.post("/api/chat")
    def chat(request: ChatRequest) -> Dict[str, Any]:
        try:
            return agent.handle(request.message, actor="demo.operator")
        except Exception as exc:  # pragma: no cover - defensive API boundary
            raise HTTPException(status_code=500, detail=f"agent_error: {exc}") from exc

    @app.post("/api/approvals/{approval_id}")
    def resolve_approval(approval_id: str, request: ApprovalRequest) -> Any:
        try:
            result = agent.resolve_approval(
                approval_id,
                request.decision == "approve",
                actor="demo.manager",
            )
        except Exception as exc:  # pragma: no cover - defensive API boundary
            raise HTTPException(status_code=500, detail=f"approval_error: {exc}") from exc
        if result.get("status") == "error" and result.get("error") == "approval_not_found":
            return JSONResponse(status_code=404, content=result)
        return result

    @app.get("/api/evals")
    def evals() -> Any:
        report_path = settings.reports_dir / "eval-results.json"
        if not report_path.exists():
            raise HTTPException(
                status_code=404,
                detail="评测报告尚未生成，请先在项目根目录运行：python scripts/run_eval.py",
            )
        return json.loads(report_path.read_text(encoding="utf-8"))

    @app.get("/api/audit")
    def recent_audit(limit: int = 20) -> Dict[str, Any]:
        limit = max(1, min(100, limit))
        return {"entries": audit.recent(limit)}

    if settings.web_dir.exists():
        app.mount("/", StaticFiles(directory=str(settings.web_dir), html=True), name="web")

    return app


def run() -> None:
    import uvicorn

    settings = Settings.from_env()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)


app = create_app()


if __name__ == "__main__":  # pragma: no cover
    run()
