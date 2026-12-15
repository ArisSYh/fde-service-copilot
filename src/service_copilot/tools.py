from __future__ import annotations

import json
import threading
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

OPEN_STATUSES = {"待派工", "处理中", "已升级"}


def _error(code: str, message: str) -> Dict[str, Any]:
    return {"ok": False, "error": code, "message": message}


class ToolService:
    """Mock back-office systems (CRM, warranty, work orders, parts inventory).

    Everything is in-memory so the demo can run without infrastructure. The
    interfaces mirror what a real FDE would wrap from customer systems.
    """

    def __init__(self, data_dir: Path, today: date) -> None:
        self.data_dir = Path(data_dir)
        self.today = today
        self._lock = threading.RLock()

        devices = json.loads((self.data_dir / "devices.json").read_text(encoding="utf-8"))
        parts = json.loads((self.data_dir / "parts.json").read_text(encoding="utf-8"))
        work_orders = json.loads((self.data_dir / "work_orders.json").read_text(encoding="utf-8"))

        self.devices: Dict[str, Dict[str, Any]] = {
            row["device_id"]: dict(row) for row in devices.get("devices", [])
        }
        self.parts: Dict[str, Dict[str, Any]] = {
            row["part_no"]: dict(row) for row in parts.get("parts", [])
        }
        self.work_orders: Dict[str, Dict[str, Any]] = {
            row["work_order_id"]: dict(row) for row in work_orders.get("work_orders", [])
        }
        self.part_orders: List[Dict[str, Any]] = []
        self._next_work_order = self._max_suffix("WO-", self.work_orders) + 1
        self._next_part_order = 2001

    @staticmethod
    def _max_suffix(prefix: str, rows: Dict[str, Dict[str, Any]]) -> int:
        best = 1000
        for key in rows:
            if key.startswith(prefix):
                try:
                    best = max(best, int(key[len(prefix) :]))
                except ValueError:
                    continue
        return best

    # ------------------------------------------------------------------ reads
    def get_device(self, device_id: str) -> Dict[str, Any]:
        device = self.devices.get(device_id)
        if not device:
            return _error("device_not_found", f"未找到设备 {device_id}，请核对设备编号。")
        return {"ok": True, "data": dict(device)}

    def get_warranty(self, device_id: str) -> Dict[str, Any]:
        device = self.devices.get(device_id)
        if not device:
            return _error("device_not_found", f"未找到设备 {device_id}，请核对设备编号。")
        until = date.fromisoformat(device["warranty_until"])
        days = (until - self.today).days
        data = {
            "device_id": device_id,
            "warranty_until": device["warranty_until"],
            "warranty_level": device.get("warranty_level", "标准保"),
            "in_warranty": days >= 0,
            "days_remaining": max(0, days),
            "days_expired": max(0, -days),
        }
        return {"ok": True, "data": data}

    def list_work_orders(self, device_id: Optional[str] = None) -> Dict[str, Any]:
        if device_id and device_id not in self.devices:
            return _error("device_not_found", f"未找到设备 {device_id}，请核对设备编号。")
        rows = [
            dict(row)
            for row in self.work_orders.values()
            if not device_id or row["device_id"] == device_id
        ]
        rows.sort(key=lambda row: row.get("opened_on", ""), reverse=True)
        return {"ok": True, "data": rows}

    # ----------------------------------------------------------------- writes
    def create_work_order(
        self,
        device_id: str,
        summary: str,
        priority: str = "普通",
        actor: str = "demo.operator",
    ) -> Dict[str, Any]:
        if device_id not in self.devices:
            return _error("device_not_found", f"未找到设备 {device_id}，请核对设备编号。")
        if priority not in {"普通", "紧急"}:
            return _error("invalid_priority", "工单优先级只能是“普通”或“紧急”。")
        clean_summary = (summary or "").strip()[:240] or "未填写摘要"
        with self._lock:
            work_order_id = f"WO-{self._next_work_order}"
            self._next_work_order += 1
            record = {
                "work_order_id": work_order_id,
                "device_id": device_id,
                "summary": clean_summary,
                "priority": priority,
                "status": "待派工",
                "opened_on": self.today.isoformat(),
                "assignee": "",
                "escalations": [],
                "created_by": actor,
            }
            self.work_orders[work_order_id] = record
        return {"ok": True, "data": dict(record)}

    def order_part(
        self,
        device_id: str,
        part_no: str,
        actor: str = "demo.operator",
    ) -> Dict[str, Any]:
        if device_id not in self.devices:
            return _error("device_not_found", f"未找到设备 {device_id}，请核对设备编号。")
        part = self.parts.get(part_no)
        if not part:
            return _error("part_not_found", f"未找到备件 {part_no}，请核对名称或编号。")
        with self._lock:
            if part.get("stock", 0) <= 0:
                return _error("out_of_stock", f"备件 {part['name']}（{part_no}）当前无库存。")
            part["stock"] = int(part["stock"]) - 1
            order_id = f"PO-{self._next_part_order}"
            self._next_part_order += 1
            record = {
                "part_order_id": order_id,
                "device_id": device_id,
                "part_no": part_no,
                "part_name": part["name"],
                "amount_cny": part["price_cny"],
                "status": "待发货",
                "eta": "24 小时内发货",
                "created_by": actor,
            }
            self.part_orders.append(record)
        return {"ok": True, "data": record}

    def escalate_work_order(
        self,
        work_order_id: str,
        reason: str = "用户要求升级",
        actor: str = "demo.operator",
        target: str = "二线支持",
    ) -> Dict[str, Any]:
        record = self.work_orders.get(work_order_id)
        if not record:
            return _error("work_order_not_found", f"未找到工单 {work_order_id}，请核对工单号。")
        with self._lock:
            record.setdefault("escalations", []).append(
                {
                    "to": target,
                    "reason": (reason or "用户要求升级")[:240],
                    "at": self.today.isoformat(),
                    "by": actor,
                }
            )
            record["status"] = "已升级"
        return {"ok": True, "data": dict(record)}

    # --------------------------------------------------------------- helpers
    def is_in_warranty(self, device_id: str) -> bool:
        result = self.get_warranty(device_id)
        return bool(result.get("ok") and result["data"]["in_warranty"])

    def latest_open_work_order(self, device_id: str) -> Optional[Dict[str, Any]]:
        candidates = [
            row
            for row in self.work_orders.values()
            if row["device_id"] == device_id and row.get("status") in OPEN_STATUSES
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda row: row.get("opened_on", ""), reverse=True)
        return dict(candidates[0])

    def precheck(self, plan: Any) -> Dict[str, Any]:
        """Validate targets before the policy gate. Returns entity context too."""
        intent = plan.intent
        context: Dict[str, Any] = {}

        if intent in {"get_device", "get_warranty"}:
            device = self.devices.get(plan.device_id or "")
            if not device:
                return _error(
                    "device_not_found",
                    f"未找到设备 {plan.device_id or '（未提供）'}，请核对设备编号。",
                )
            context["device"] = dict(device)
            return {"ok": True, "context": context}

        if intent == "list_work_orders":
            if plan.device_id:
                device = self.devices.get(plan.device_id)
                if not device:
                    return _error("device_not_found", f"未找到设备 {plan.device_id}，请核对设备编号。")
                context["device"] = dict(device)
            return {"ok": True, "context": context}

        if intent == "create_work_order":
            device = self.devices.get(plan.device_id or "")
            if not device:
                return _error(
                    "device_not_found",
                    f"未找到设备 {plan.device_id or '（未提供）'}，请核对设备编号。",
                )
            context["device"] = dict(device)
            if not (plan.summary or "").strip():
                return _error("missing_summary", "请补充工单的故障现象或处理诉求。")
            return {"ok": True, "context": context}

        if intent == "order_part":
            device = self.devices.get(plan.device_id or "")
            if not device:
                return _error(
                    "device_not_found",
                    f"未找到设备 {plan.device_id or '（未提供）'}，请核对设备编号。",
                )
            part = self.parts.get(plan.part_no or "")
            if not part:
                return _error("part_not_found", "未找到对应备件，请核对备件名称或编号。")
            context["device"] = dict(device)
            context["part"] = dict(part)
            return {"ok": True, "context": context}

        if intent == "escalate_work_order":
            record = self.work_orders.get(plan.work_order_id or "")
            if not record:
                return _error(
                    "work_order_not_found",
                    f"未找到工单 {plan.work_order_id or '（未提供）'}，请核对工单号。",
                )
            context["work_order"] = dict(record)
            return {"ok": True, "context": context}

        return {"ok": True, "context": context}
