"""跨模块流水线路由：批次追溯、工序推进、门禁、重量守恒、含水率回算。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query

from app.services.pipeline import pipeline

router = APIRouter(prefix="/api/pipeline", tags=["批次流水线"])


@router.get("/{batch_no}/trace")
def get_trace(batch_no: str) -> dict[str, Any]:
    """获取批次完整追溯链，按工序顺序排列。"""
    chain = pipeline.get_trace_chain(batch_no)
    if not chain.get("chain"):
        raise HTTPException(status_code=404, detail=f"批次 {batch_no} 尚无溯源记录")
    return chain


@router.post("/{batch_no}/advance")
def advance_batch(
    batch_no: str,
    current_module: str = Query(...),
    current_entry_id: int = Query(...),
    request_id: str = Query(default=""),
    gate_receipt_id: str = Query(default=""),
    values: dict[str, Any] | None = Body(default=None),
) -> dict[str, Any]:
    """将指定批次从当前工序推进到下一道工序。"""
    return _advance_impl(batch_no, current_module, current_entry_id, request_id,
                         values, gate_receipt_id)


def _advance_impl(batch_no: str, current_module: str, current_entry_id: int,
                  request_id: str, values: dict[str, Any] | None,
                  gate_receipt_id: str = "") -> dict[str, Any]:
    entry, message = pipeline.advance_batch(
        current_module, current_entry_id, batch_no, request_id, values,
        gate_receipt_id=gate_receipt_id)
    if entry is None:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "message": message, "entry": entry,
            "gate_receipt_id": entry.get("签收依据回执", ""),
            "evidence": entry.get("签收依据", [])}


@router.get("/{batch_no}/gate")
def check_gate(
    batch_no: str,
    current_module: str = Query(default=""),
    current_entry_id: int | None = Query(default=None),
    request_id: str = Query(default=""),
) -> dict[str, Any]:
    """获取批次门禁检查结论，并签发记录本次签收依据的回执。"""
    detail = pipeline.gate_check_with_receipt(
        batch_no, current_module=current_module,
        current_entry_id=current_entry_id, request_id=request_id)
    return {"ok": detail["passed"], "detail": detail}


@router.get("/{batch_no}/requests")
def list_requests(batch_no: str, status: str | None = Query(default=None)) -> dict[str, Any]:
    """回查该批次的推进请求（含在途、失败、成功）。"""
    from app.store import store as _store
    return {"ok": True, "items": _store.list_requests(batch_no=batch_no, status=status)}


@router.get("/{batch_no}/gate-receipts")
def list_gate_receipts(batch_no: str) -> dict[str, Any]:
    """回查该批次签发过的门禁回执及其签收依据。"""
    from app.store import store as _store
    return {"ok": True, "items": _store.list_receipts(batch_no=batch_no)}


@router.get("/requests/{request_id}")
def get_request(request_id: str) -> dict[str, Any]:
    """回查单次推进请求：办成没有、用了哪份签收依据、草稿落在哪。"""
    from app.services.testing import TestingService
    from app.store import store as _store
    record = _store.get_request(request_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"请求 {request_id} 不存在")
    entry = None
    if record.get("entry_id") and record.get("entry_module"):
        entry = _store.find(record["entry_module"], int(record["entry_id"]))

    # 回查期间这份签收依据是否被改批
    testing = TestingService()
    evidence_review = []
    for item in record.get("evidence", []):
        row = _store.find("testing", int(item.get("report_id", 0)))
        if row is None:
            evidence_review.append({**item, "当前归属": None, "改批": True})
            continue
        attribution = testing.attribution_of(row)
        evidence_review.append({
            **item,
            "当前归属": attribution["批次号"],
            "当前归属状态": attribution["归属状态"],
            "改批": attribution["批次号"] != item.get("batch_no"),
        })
    return {"ok": True, "request": record, "entry": entry, "evidence_review": evidence_review}


@router.get("/{batch_no}/weight-conservation")
def weight_conservation(batch_no: str) -> dict[str, Any]:
    """检查批次的重量守恒。"""
    result = pipeline.check_weight_conservation(batch_no)
    return {"ok": result["conservation_ok"], "detail": result}


@router.post("/{batch_no}/moisture-recalc")
def recalc_moisture(batch_no: str, process_module: str = Query(...)) -> dict[str, Any]:
    """回算指定工序节点的含水率。"""
    result = pipeline.recalc_moisture_at_node(batch_no, process_module)
    if result is None:
        raise HTTPException(status_code=404, detail=f"批次 {batch_no} 在工序 {process_module} 无记录")
    return {"ok": True, "detail": result}


@router.post("/{batch_no}/freeze-downstream")
def freeze_downstream(
    batch_no: str,
    defect_entry_id: int = Query(...),
    reason: str = Query(default="不合格处置"),
) -> dict[str, Any]:
    """冻结批次中不合格发现点之后的所有下游记录。"""
    count, keys = pipeline.freeze_batch_downstream(batch_no, defect_entry_id, reason)
    return {"ok": True, "frozen_count": count, "frozen_keys": keys}


@router.post("/sample/{sample_entry_id}/link")
def link_sample(
    sample_entry_id: int,
    process_module: str = Query(...),
    process_entry_id: int = Query(...),
) -> dict[str, Any]:
    """将样品留样关联到具体工序记录。"""
    sample, message = pipeline.link_sample_to_node(sample_entry_id, process_module, process_entry_id)
    if sample is None:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "message": message, "sample": sample}


@router.post("/audit/{audit_entry_id}/review")
def update_audit_review(
    audit_entry_id: int,
    review_conclusion: str = Query(...),
) -> dict[str, Any]:
    """回写内审巡查的复查结论并同步关联整改事项。"""
    entry, message = pipeline.update_audit_review(audit_entry_id, review_conclusion)
    if entry is None:
        raise HTTPException(status_code=404, detail=message)
    return {"ok": True, "message": message, "entry": entry}


@router.get("/events")
def list_events(
    module: str | None = Query(default=None),
    entry_id: int | None = Query(default=None),
) -> dict[str, Any]:
    """获取事件日志。"""
    events = store().get_events(module=module, entry_id=entry_id)
    return {"ok": True, "events": events}


def store():
    from app.store import store as _store
    return _store