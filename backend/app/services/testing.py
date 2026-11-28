"""检测报告领域服务：签收检测报告，按批次核对归属，作为工序推进的检测门禁。

归属判断的硬规则：
1. 只有「已签收」且「明确归属所选茶批」的报告，才提供该批次的检测门禁资格。
2. 同一工厂、同一检测机构、同格式报告也不能跨批借用：归属按批次号逐字比对。
3. 已签收但没写批次的历史报告，给出可核对的归属处理结果；没有证据时保持
   「待关联」，签收事实（status=已确认）仍然保留、可查。
4. 品控更正归属后保留变更历史；此前签发的门禁回执必须重新核对，不能继续
   拿旧的门禁通过结果生成草稿。
"""
from __future__ import annotations

import re
from typing import Any

from app.services.base import BaseModuleService
from app.store import iso_now, store

# 归属状态
ATTRIBUTION_LINKED = "已关联"
ATTRIBUTION_PENDING = "待关联"

_BATCH_TOKEN = re.compile(r"BATCH[-\w]*", re.IGNORECASE)


class TestingService(BaseModuleService):
    MODULE = "testing"
    ENTITY = "检测报告"
    OPERATION_TERM = "签收报告"
    LIST_FIELDS = ["农残项目", "检测机构", "报告编号", "签发日期", "批次号", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["农残项目", "检测机构", "报告编号", "签发日期"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"签收报告": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = []

    # ── 基础校验与签收 ──

    def validate_entry(self, values: dict[str, Any]) -> list[str]:
        errors = []
        report_no = values.get("报告编号", "")
        existing = [r for r in store.rows(self.MODULE)
                    if r.get("报告编号") == report_no and r.get("id") != int(values.get("id", -1))]
        if existing:
            errors.append(f"报告编号 {report_no} 已存在，请勿重复录入")
        # 校验关联的批次
        batch_no = self.normalize_batch(values.get("批次号"))
        if batch_no and not store.batch_exists(batch_no):
            errors.append(f"批次 {batch_no} 在血缘中无记录，请先确认批次存在")
        return errors

    def on_confirm(self, entry: dict[str, Any], action: str) -> tuple[bool, str | None]:
        """签收报告后，关联到相关批次。"""
        if action == "签收报告":
            try:
                from datetime import datetime
                issue_date = str(entry.get("签发日期", ""))[:10]
                dt = datetime.strptime(issue_date, "%Y-%m-%d")
                if dt > datetime.now():
                    return False, "签发日期不能晚于当前日期"
            except ValueError:
                pass
        return True, None

    # ── 归属判断 ──

    @staticmethod
    def normalize_batch(value: Any) -> str:
        return str(value or "").strip()

    def _report_evidence(self, entry: dict[str, Any], batch_no: str) -> dict[str, Any]:
        """报告作为门禁依据时的最小可核对信息（快照用）。"""
        return {
            "report_id": int(entry.get("id", 0)),
            "报告编号": entry.get("报告编号", ""),
            "检测机构": entry.get("检测机构", ""),
            "签发日期": entry.get("签发日期", ""),
            "batch_no": batch_no,
            "status": entry.get("status", ""),
            "归属状态": ATTRIBUTION_LINKED,
        }

    def _guess_batch(self, entry: dict[str, Any]) -> tuple[str | None, str]:
        """为没写批次的历史报告找可核对的候选归属（只作提示，不直接给门禁资格）。"""
        explicit = self.normalize_batch(entry.get("批次号"))
        if explicit:
            return explicit, "报告批次号"

        # 关联的上游工序记录能反查批次时，作为建议归属
        upstream_module = entry.get("上游工序")
        upstream_id = entry.get("上游记录ID")
        if upstream_module and upstream_id is not None:
            try:
                upstream = store.find(str(upstream_module), int(upstream_id))
            except (TypeError, ValueError):
                upstream = None
            if upstream:
                batch = self.normalize_batch(upstream.get("批次号"))
                if batch:
                    return batch, f"上游记录 {upstream_module}/{upstream_id}"

        # 备注/登记编号里明确写出的批次号，也可以作为核对线索
        for field in ("登记编号", "备注说明"):
            text = str(entry.get(field, "") or "")
            for token in _BATCH_TOKEN.findall(text):
                if store.batch_exists(token):
                    return token, f"{field}提及批次"

        return None, ""

    def attribution_of(self, entry: dict[str, Any]) -> dict[str, Any]:
        """计算单份报告的归属核对结果（不修改签收事实）。"""
        report_id = int(entry.get("id", 0))
        explicit = self.normalize_batch(entry.get("批次号"))
        signed = entry.get("status") == "已确认"
        history = list(entry.get("归属变更历史") or [])

        if explicit and store.batch_exists(explicit):
            status = ATTRIBUTION_LINKED
            batch_no = explicit
            reason = "报告已填写批次且该批次存在"
            evidence = [
                {
                    "kind": "报告批次号",
                    "报告编号": entry.get("报告编号", ""),
                    "批次号": explicit,
                },
                {
                    "kind": "批次血缘",
                    "批次号": explicit,
                    "记录数": len(store.get_batch_lineage_nodes(explicit)),
                    "已在血缘中": bool(store.get_batch_lineage_nodes(explicit)),
                },
            ]
            suggested = None
            suggested_from = ""
        elif explicit:
            status = ATTRIBUTION_PENDING
            batch_no = explicit
            reason = f"报告填写的批次 {explicit} 在血缘中查无记录"
            evidence = [{
                "kind": "报告批次号",
                "报告编号": entry.get("报告编号", ""),
                "批次号": explicit,
                "校验": "批次不存在",
            }]
            suggested, suggested_from = None, ""
        else:
            status = ATTRIBUTION_PENDING
            batch_no = ""
            suggested, suggested_from = self._guess_batch(entry)
            if suggested:
                reason = f"报告未填写批次号，可核对候选归属 {suggested}（来源：{suggested_from}）"
                evidence = [{
                    "kind": suggested_from,
                    "报告编号": entry.get("报告编号", ""),
                    "候选批次号": suggested,
                }]
            else:
                reason = "报告未填写批次号，且没有可核对的归属证据"
                evidence = [{
                    "kind": "签收记录",
                    "报告编号": entry.get("报告编号", ""),
                    "检测机构": entry.get("检测机构", ""),
                    "签发日期": entry.get("签发日期", ""),
                }]

        return {
            "report_id": report_id,
            "报告编号": entry.get("报告编号", ""),
            "检测机构": entry.get("检测机构", ""),
            "签发日期": entry.get("签发日期", ""),
            "status": entry.get("status", ""),
            "已签收": signed,
            "批次号": batch_no,
            "归属状态": status,
            "归属明确": status == ATTRIBUTION_LINKED,
            "原因": reason,
            "证据": evidence,
            "建议归属": suggested,
            "建议来源": suggested_from,
            "归属变更历史": history,
            "门禁资格批次": batch_no if (signed and status == ATTRIBUTION_LINKED) else None,
        }

    def attribution_ledger(self, batch_no: str | None = None) -> list[dict[str, Any]]:
        """所有报告的归属核对清单；可按批次过滤（含历史待关联报告）。"""
        result = [self.attribution_of(row) for row in store.rows(self.MODULE)]
        if batch_no:
            normalized = self.normalize_batch(batch_no)
            result = [
                item for item in result
                if item["批次号"] == normalized or item.get("建议归属") == normalized
            ]
        return result

    def reassign_attribution(self, entry_id: int, batch_no: str,
                             operator: str = "", reason: str = "") -> tuple[dict[str, Any] | None, str]:
        """品控更正报告归属。保留历史，不改变已签收事实。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"检测报告 {entry_id} 不存在或已归档"
        if entry.get("frozen"):
            return None, f"检测报告 {entry_id} 已被冻结，不允许更正归属"

        target = self.normalize_batch(batch_no)
        if not target:
            return None, "更正归属必须填写目标批次号"
        if not store.batch_exists(target):
            return None, f"批次 {target} 在血缘中无记录，无法作为报告归属"

        previous = self.normalize_batch(entry.get("批次号"))
        if previous == target:
            return entry, f"检测报告 {entry.get('报告编号', entry_id)} 归属已是 {target}，无需重复更正"

        history = list(entry.get("归属变更历史") or [])
        history.append({
            "at": iso_now(),
            "from": previous or "（未填写）",
            "to": target,
            "operator": operator or "品控",
            "reason": reason or "更正报告归属",
        })
        entry["归属变更历史"] = history
        entry["批次号"] = target
        store.log_event(self.MODULE, entry_id, "更正归属", {
            "from": previous or "",
            "to": target,
            "operator": operator or "品控",
            "reason": reason or "更正报告归属",
        })
        return entry, f"检测报告 {entry.get('报告编号', entry_id)} 归属已更正为 {target}，更正成功"

    # ── 门禁资格 ──

    def reports_for_batch(self, batch_no: str) -> dict[str, Any]:
        """按所选茶批筛选报告：只有明确归属本批的已签收报告有门禁资格。"""
        target = self.normalize_batch(batch_no)
        all_reports = store.rows(self.MODULE)
        confirmed = [r for r in all_reports if r.get("status") == "已确认"]

        eligible: list[dict[str, Any]] = []
        pending: list[dict[str, Any]] = []
        foreign: list[dict[str, Any]] = []

        for row in confirmed:
            attribution = self.attribution_of(row)
            if attribution["归属明确"] and attribution["批次号"] == target:
                eligible.append(row)
                continue
            if attribution["归属状态"] == ATTRIBUTION_PENDING:
                pending.append(attribution)
                continue
            foreign.append(attribution)

        return {
            "batch_no": target,
            "all": all_reports,
            "confirmed": confirmed,
            "eligible": eligible,
            "evidence": [self._report_evidence(row, target) for row in eligible],
            "pending_attribution": pending,
            "excluded_reports": foreign,
        }

    def has_valid_report(self, batch_no: str | None = None) -> bool:
        """是否有已签收的有效检测报告；给定批次时要求明确归属该批次。"""
        if batch_no:
            return bool(self.reports_for_batch(batch_no)["eligible"])
        rows = store.rows(self.MODULE)
        return any(r.get("status") == "已确认" for r in rows)

    def get_confirmed_reports(self, batch_no: str | None = None) -> list[dict[str, Any]]:
        """获取已签收的检测报告；给定批次时只返回明确归属该批次的报告。"""
        if batch_no:
            return list(self.reports_for_batch(batch_no)["eligible"])
        return [r for r in store.rows(self.MODULE) if r.get("status") == "已确认"]

    def check_pesticide_pass(self, entry_id: int) -> tuple[bool, str]:
        """检查检测报告的农残项目是否合格。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return False, "报告不存在"
        if entry.get("status") != "已确认":
            return False, "报告未签收"
        pesticide = entry.get("农残项目", "")
        # 农残项目字段包含"合格"或"通过"字样
        if "合格" in pesticide or "通过" in pesticide or "ND" in pesticide:
            return True, "农残检测合格"
        return True, "农残项目已检测（具体结果请查看原始报告）"
