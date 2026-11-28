"""内存数据仓库：支持批次血缘、事件日志、状态冻结与幂等校验。

真实项目里这里会换成数据库访问层；当前实现只依赖标准库，保证克隆下来就能起。
"""
from __future__ import annotations

import copy
import time
from datetime import datetime
from typing import Any

from app.seed import SEED_ROWS


def iso_now() -> str:
    """统一的事件时间格式：本地时间、精确到秒。"""
    return datetime.now().isoformat(timespec="seconds")


class Store:
    def __init__(self) -> None:
        self._tables: dict[str, list[dict[str, Any]]] = {
            name: [dict(row) for row in rows] for name, rows in SEED_ROWS.items()
        }
        # 批次号 -> 跨模块记录引用列表，每项 {"module": str, "entry_id": int}
        self._lineage: dict[str, list[dict[str, Any]]] = {}
        # 事件日志：每项 {"ts": float, "module": str, "entry_id": int, "action": str, "detail": dict}
        self._events: list[dict[str, Any]] = []
        # 幂等请求缓存：request_id -> 上次执行结果
        self._idempotency: dict[str, dict[str, Any]] = {}
        # 冻结标记：被不合格处置关联的记录 id -> True
        self._frozen: dict[tuple[str, int], str] = {}
        # 门禁回执：receipt_id -> 回执快照。回执记录的是“当时看过的那份签收依据”。
        self._gate_receipts: dict[str, dict[str, Any]] = {}
        self._receipt_seq = 0
        # 工序推进请求日志：request_id -> 请求状态（pending/succeeded/failed）
        self._requests: dict[str, dict[str, Any]] = {}
        # 初始化建种子血缘索引
        self._build_lineage_from_seed()

    # ── 表操作 ──

    def module_names(self) -> list[str]:
        return sorted(self._tables)

    def rows(self, module: str) -> list[dict[str, Any]]:
        return self._tables.setdefault(module, [])

    def find(self, module: str, entry_id: int) -> dict[str, Any] | None:
        for row in self.rows(module):
            if int(row.get("id", 0)) == entry_id:
                return row
        return None

    # ── 概览 ──

    def overview(self) -> dict[str, object]:
        modules: list[dict[str, object]] = []
        for name in self.module_names():
            rows = self.rows(name)
            modules.append({
                "name": name,
                "created": len(rows),
                "pending": sum(1 for row in rows if row.get("pending")),
                "abnormal": sum(1 for row in rows if row.get("abnormal")),
                "frozen": sum(1 for row in rows if row.get("frozen")),
            })
        cards = [
            {"label": "业务模块", "value": len(modules)},
            {"label": "今日新增", "value": sum(int(item["created"]) for item in modules)},
            {"label": "待处理", "value": sum(int(item["pending"]) for item in modules)},
            {"label": "异常量", "value": sum(int(item["abnormal"]) for item in modules)},
            {"label": "冻结数", "value": sum(int(item["frozen"]) for item in modules)},
        ]
        return {"cards": cards, "modules": modules}

    # ── 事件日志 ──

    def log_event(self, module: str, entry_id: int, action: str, detail: dict[str, Any] | None = None) -> None:
        self._events.append({
            "ts": time.time(),
            "at": iso_now(),
            "module": module,
            "entry_id": entry_id,
            "action": action,
            "detail": detail or {},
        })

    def get_events(self, module: str | None = None, entry_id: int | None = None) -> list[dict[str, Any]]:
        result = self._events
        if module:
            result = [e for e in result if e["module"] == module]
        if entry_id is not None:
            result = [e for e in result if e["entry_id"] == entry_id]
        return result

    # ── 批次血缘 ──

    def register_lineage(self, batch_no: str, module: str, entry_id: int) -> None:
        if batch_no not in self._lineage:
            self._lineage[batch_no] = []
        # 避免重复注册
        if not any(e["module"] == module and e["entry_id"] == entry_id for e in self._lineage[batch_no]):
            self._lineage[batch_no].append({"module": module, "entry_id": entry_id})

    def get_lineage(self, batch_no: str) -> list[dict[str, Any]]:
        """返回批次的完整血缘链，包含每条记录的当前数据。"""
        entries = self._lineage.get(batch_no, [])
        result = []
        for entry in entries:
            row = self.find(entry["module"], entry["entry_id"])
            if row:
                result.append({
                    "module": entry["module"],
                    "entry_id": entry["entry_id"],
                    "data": dict(row),
                })
        return result

    def get_batch_lineage_nodes(self, batch_no: str) -> list[dict[str, Any]]:
        """返回批次血缘链中所有原始记录引用（不含当前数据副本）。"""
        return [dict(e) for e in self._lineage.get(batch_no, [])]

    def batch_exists(self, batch_no: str) -> bool:
        """批次是否已在本仓库的血缘索引中登记。"""
        return bool(str(batch_no or "").strip()) and bool(self._lineage.get(str(batch_no).strip()))

    # ── 幂等 ──

    def check_idempotent(self, request_id: str) -> dict[str, Any] | None:
        return self._idempotency.get(request_id)

    def record_idempotent(self, request_id: str, result: dict[str, Any]) -> None:
        self._idempotency[request_id] = dict(result)

    # ── 门禁回执 ──
    #
    # 回执不是“永久通行证”：它只记录签发时看到的签收依据快照。
    # 推进写草稿前必须拿回执再核对一次当前报告归属，归属变了就作废。

    def next_receipt_id(self) -> str:
        self._receipt_seq += 1
        return f"GATE-{self._receipt_seq:06d}"

    def save_receipt(self, receipt: dict[str, Any]) -> dict[str, Any]:
        snapshot = copy.deepcopy(receipt)
        self._gate_receipts[snapshot["receipt_id"]] = snapshot
        return snapshot

    def get_receipt(self, receipt_id: str) -> dict[str, Any] | None:
        return self._gate_receipts.get(receipt_id)

    def touch_receipt(self, receipt_id: str, request_id: str) -> None:
        """记录回执最近一次被实际用于推进。"""
        receipt = self._gate_receipts.get(receipt_id)
        if receipt is not None:
            receipt["last_used_at"] = iso_now()
            receipt["last_request_id"] = request_id

    def list_receipts(self, batch_no: str | None = None) -> list[dict[str, Any]]:
        receipts = list(self._gate_receipts.values())
        if batch_no:
            receipts = [r for r in receipts if r.get("batch_no") == batch_no]
        return [copy.deepcopy(r) for r in receipts]

    # ── 推进请求日志（含在途、成功、失败）──

    def get_request(self, request_id: str) -> dict[str, Any] | None:
        record = self._requests.get(request_id)
        return copy.deepcopy(record) if record else None

    def begin_request(self, request_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """登记一次推进请求为在途。已有记录则原样返回，不覆盖首次请求信息。"""
        if request_id not in self._requests:
            self._requests[request_id] = {
                "request_id": request_id,
                "status": "pending",
                "payload": copy.deepcopy(payload),
                "started_at": iso_now(),
                "finished_at": None,
                "message": "",
                "entry_id": None,
                "entry_module": None,
                "receipt_id": None,
                "evidence": [],
                "error": None,
            }
        return copy.deepcopy(self._requests[request_id])

    def finish_request(self, request_id: str, status: str, message: str,
                       *, entry_id: int | None = None, entry_module: str | None = None,
                       receipt_id: str | None = None, evidence: list[dict[str, Any]] | None = None,
                       error: str | None = None) -> dict[str, Any]:
        record = self._requests.get(request_id)
        if record is None:
            record = self.begin_request(request_id, {})
        record.update({
            "status": status,
            "message": message,
            "finished_at": iso_now(),
            "entry_id": entry_id,
            "entry_module": entry_module,
            "receipt_id": receipt_id,
            "evidence": copy.deepcopy(evidence or []),
            "error": error,
        })
        return copy.deepcopy(record)

    def update_request(self, request_id: str, **fields: Any) -> dict[str, Any]:
        """写入请求执行过程中的关键状态（例如草稿已落库），供重提时回查。"""
        record = self._requests.get(request_id)
        if record is None:
            record = self.begin_request(request_id, {})
        record.update(fields)
        return copy.deepcopy(record)

    def list_requests(self, batch_no: str | None = None,
                      status: str | None = None) -> list[dict[str, Any]]:
        records = list(self._requests.values())
        if batch_no:
            records = [r for r in records if r.get("payload", {}).get("batch_no") == batch_no]
        if status:
            records = [r for r in records if r.get("status") == status]
        return [copy.deepcopy(r) for r in records]

    # ── 冻结 ──

    def freeze_entry(self, module: str, entry_id: int, reason: str) -> bool:
        row = self.find(module, entry_id)
        if row is None:
            return False
        row["frozen"] = True
        row["freeze_reason"] = reason
        self._frozen[(module, entry_id)] = reason
        return True

    def is_frozen(self, module: str, entry_id: int) -> bool:
        return self._frozen.get((module, entry_id)) is not None

    def get_frozen_reason(self, module: str, entry_id: int) -> str | None:
        return self._frozen.get((module, entry_id))

    # ── 重量/损耗计算辅助 ──

    def parse_weight(self, val: Any) -> float:
        """将业务字段值转为公斤数。"""
        try:
            return float(str(val).replace("kg", "").replace("斤", "").strip())
        except (ValueError, TypeError):
            return 0.0

    def record_weight_after_loss(self, row: dict[str, Any], input_weight_field: str,
                                  loss_field: str) -> float:
        """根据投入重量和损耗率计算产出重量并写入记录。"""
        input_weight = self.parse_weight(row.get(input_weight_field, 0))
        loss_rate = self.parse_weight(row.get(loss_field, 0)) / 100.0
        output_weight = round(input_weight * (1.0 - loss_rate), 3)
        row["产出重量"] = output_weight
        return output_weight

    # ── 种子血缘初始化 ──

    def _build_lineage_from_seed(self) -> None:
        """从种子数据中提取批次号并建立初始血缘索引。"""
        batch_modules = ["picking", "withering", "fixing", "rolling",
                         "fermentation", "drying", "grading", "blending",
                         "packing", "trace_code", "shipment"]
        for mod in batch_modules:
            for row in self.rows(mod):
                batch_no = row.get("批次号") or row.get("登记编号", "")
                if batch_no and "BATCH-" in str(batch_no):
                    self.register_lineage(batch_no, mod, int(row["id"]))


store = Store()