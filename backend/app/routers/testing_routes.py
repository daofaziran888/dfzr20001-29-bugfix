"""检测报告归属路由：核对报告归属、更正归属、回查待关联历史报告。

独立于通用资源路由，必须注册在 /api/{module}/{entry_id} 之前，
否则 "attribution" 会被当成 entry_id 解析。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.services.testing import TestingService

router = APIRouter(prefix="/api/testing", tags=["检测报告归属"])


@router.get("/attribution")
def attribution_ledger(batch_no: str | None = Query(default=None)) -> dict[str, Any]:
    """列出报告的归属核对结果；可按批次筛选（含待关联历史报告）。"""
    service = TestingService()
    items = service.attribution_ledger(batch_no)
    return {
        "ok": True,
        "batch_no": batch_no or "",
        "items": items,
        "linked": sum(1 for item in items if item["归属状态"] == "已关联"),
        "pending": sum(1 for item in items if item["归属状态"] == "待关联"),
    }


@router.post("/{entry_id}/attribution")
def reassign_attribution(
    entry_id: int,
    batch_no: str = Query(...),
    operator: str = Query(default="品控"),
    reason: str = Query(default="更正报告归属"),
) -> dict[str, Any]:
    """品控更正报告归属：保留签收事实与变更历史。"""
    service = TestingService()
    entry, message = service.reassign_attribution(entry_id, batch_no, operator, reason)
    if entry is None:
        raise HTTPException(status_code=400, detail=message)
    attribution = service.attribution_of(entry)
    return {"ok": True, "message": message, "entry": entry, "attribution": attribution}
