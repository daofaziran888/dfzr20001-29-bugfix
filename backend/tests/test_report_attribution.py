"""检测报告归属与工序推进门禁的端到端场景测试。

覆盖的真实业务链路：
- 甲乙两批同厂、同检测机构、同格式报告，不能互借检测资格；
- 甲批已签收报告改批给乙批后，甲批在途请求恢复时必须重新核对；
- 未填批次的历史已签收报告保持待关联，签收事实仍可查；
- 看板回执与草稿都要写明本次用过的签收依据；
- 同一次推进重交不生成第二条下游记录；
- 首次回应丢失后按原请求重提，能回查报告更正与草稿真实出处。
"""
from __future__ import annotations

import unittest

from app.services import service_for
from app.services.pipeline import pipeline
from app.store import store


class AttributionScenarioBase(unittest.TestCase):
    def setUp(self):
        # 每个用例在干净的仓库副本上跑：把种子数据恢复到初始状态
        from app.seed import SEED_ROWS
        store._tables = {name: [dict(row) for row in rows] for name, rows in SEED_ROWS.items()}
        store._lineage.clear()
        store._events.clear()
        store._idempotency.clear()
        store._frozen.clear()
        store._gate_receipts.clear()
        store._requests.clear()
        store._receipt_seq = 0
        store._build_lineage_from_seed()

        self.testing = service_for("testing")

        # 资质门禁就绪
        for r in store.rows("certification"):
            r["status"] = "已确认"
            r["有效期至"] = "2027-12-31"

        self.batch_a = "BATCH-JIA-001"
        self.batch_b = "BATCH-YI-001"
        self._build_batch(self.batch_a, picking_id=1, api_no="JIA-API")
        self._build_batch(self.batch_b, picking_id=2, api_no="YI-API")

        # 同一家检测机构、同格式的两份报告
        self.report_a, errors = self.testing.create_entry({
            "农残项目": "ND 合格",
            "检测机构": "同一检测中心",
            "报告编号": "RPT-JIA-001",
            "签发日期": "2026-11-01",
            "批次号": self.batch_a,
        })
        self.assertEqual(errors, [], errors)
        self.report_b, errors = self.testing.create_entry({
            "农残项目": "ND 合格",
            "检测机构": "同一检测中心",
            "报告编号": "RPT-YI-001",
            "签发日期": "2026-11-01",
            "批次号": self.batch_b,
        })
        self.assertEqual(errors, [], errors)

    def _build_batch(self, batch_no: str, picking_id: int, api_no: str):
        row = store.find("picking", picking_id)
        row["status"] = "已确认"
        row["批次号"] = batch_no
        row["鲜叶重量"] = "100"
        row["登记编号"] = f"{batch_no}-PICK"
        store.register_lineage(batch_no, "picking", picking_id)

    def sign(self, entry):
        entry["status"] = "待确认"
        signed, message = self.testing.run_action(int(entry["id"]), "签收报告")
        self.assertIsNotNone(signed, message)
        self.assertEqual(signed["status"], "已确认")
        return signed

    def advance_a(self, request_id: str = "", gate_receipt_id: str = ""):
        return pipeline.advance_batch(
            "picking", 1, self.batch_a, request_id=request_id,
            gate_receipt_id=gate_receipt_id)


class TestNoCrossBatchBorrowing(AttributionScenarioBase):
    def test_only_signed_reports_of_selected_batch_grant_gate(self):
        """只签收甲批报告时，乙批门禁不通过。"""
        self.sign(self.report_a)

        detail_a = pipeline.get_gate_detail(self.batch_a)
        self.assertTrue(detail_a["passed"], detail_a["message"])
        self.assertEqual([e["报告编号"] for e in detail_a["evidence"]], ["RPT-JIA-001"])

        detail_b = pipeline.get_gate_detail(self.batch_b)
        self.assertFalse(detail_b["passed"])
        self.assertIn("RPT-JIA-001", detail_b["message"])
        self.assertEqual(detail_b["evidence"], [])

        entry, message = pipeline.advance_batch("picking", 2, self.batch_b)
        self.assertIsNone(entry, message)
        self.assertIn("门禁未通过", message)

    def test_same_org_same_format_reports_do_not_share_qualification(self):
        """同厂同机构同格式，两份报告仍按批次各管各的。"""
        self.sign(self.report_a)
        self.sign(self.report_b)

        witness_a = self.testing.reports_for_batch(self.batch_a)["evidence"]
        witness_b = self.testing.reports_for_batch(self.batch_b)["evidence"]
        self.assertEqual([w["报告编号"] for w in witness_a], ["RPT-JIA-001"])
        self.assertEqual([w["报告编号"] for w in witness_b], ["RPT-YI-001"])

        entry_a, msg_a = self.advance_a()
        self.assertIsNotNone(entry_a, msg_a)
        self.assertEqual(entry_a["签收依据"][0]["报告编号"], "RPT-JIA-001")

        entry_b, msg_b = pipeline.advance_batch("picking", 2, self.batch_b)
        self.assertIsNotNone(entry_b, msg_b)
        self.assertEqual(entry_b["签收依据"][0]["报告编号"], "RPT-YI-001")


class TestAttributionCorrectionInFlight(AttributionScenarioBase):
    def test_gate_receipt_with_corrected_report_cannot_draft(self):
        """甲批已查到报告通过但未写草稿；品控改归属为乙后恢复，不得继续生成草稿。"""
        self.sign(self.report_a)
        request_id = "REQ-INFLIGHT-A"

        # 门禁检查签发回执，此时甲批有资格；草稿尚未写入（模拟首次推进入库前中断）
        detail = pipeline.gate_check_with_receipt(
            self.batch_a, current_module="picking", current_entry_id=1,
            request_id=request_id)
        self.assertTrue(detail["passed"])
        receipt_id = detail["receipt_id"]

        # 品控把报告归属更正为乙批
        corrected, message = self.testing.reassign_attribution(
            int(self.report_a["id"]), self.batch_b, operator="品控", reason="报告贴错批次")
        self.assertIsNotNone(corrected, message)
        self.assertIn("更正成功", message)
        self.assertEqual(corrected["批次号"], self.batch_b)
        self.assertEqual(corrected["status"], "已确认")  # 签收事实保留

        # 恢复甲批在途请求：旧回执必须作废，不能拿原门禁通过结果继续生成草稿
        wither_rows_before = len(store.rows("withering"))
        entry, message = self.advance_a(request_id=request_id, gate_receipt_id=receipt_id)
        self.assertIsNone(entry, message)
        self.assertIn("签收依据已失效", message)
        self.assertIn("RPT-JIA-001", message)
        self.assertEqual(len(store.rows("withering")), wither_rows_before)

        # 请求记录可回查到失败原因与改批线索
        request = store.get_request(request_id)
        self.assertEqual(request["status"], "failed")
        self.assertIn("签收依据已失效", request["message"])

        # 甲批从此不再有检测门禁资格；乙批则同时拥有两份报告
        self.assertFalse(pipeline.get_gate_detail(self.batch_a)["passed"])
        self.assertFalse(pipeline.advance_batch("picking", 1, self.batch_a)[0])

    def test_after_correction_both_batches_advance_with_their_own_evidence(self):
        """更正后分别从甲乙发起新推进：各自只用本批报告。"""
        self.sign(self.report_a)
        self.sign(self.report_b)
        self.testing.reassign_attribution(int(self.report_a["id"]), self.batch_b,
                                          operator="品控", reason="报告贴错批次")

        entry_a, msg_a = self.advance_a(request_id="REQ-A-NEW")
        self.assertIsNone(entry_a, msg_a)
        self.assertIn("门禁未通过", msg_a)

        entry_b, msg_b = pipeline.advance_batch("picking", 2, self.batch_b,
                                                request_id="REQ-B-NEW")
        self.assertIsNotNone(entry_b, msg_b)
        report_nos = {item["报告编号"] for item in entry_b["签收依据"]}
        self.assertEqual(report_nos, {"RPT-YI-001", "RPT-JIA-001"})


class TestUnattributedHistoricalReport(AttributionScenarioBase):
    def test_signed_report_without_batch_stays_pending_and_facts_remain(self):
        """已签收但没填批次的历史报告：待关联、可核对，签收事实仍可查。"""
        legacy, errors = self.testing.create_entry({
            "农残项目": "ND 合格",
            "检测机构": "历史检测所",
            "报告编号": "RPT-LEGACY-001",
            "签发日期": "2026-08-01",
        })
        self.assertEqual(errors, [], errors)
        self.sign(legacy)

        ledger = self.testing.attribution_ledger()
        legacy_item = next(item for item in ledger if item["报告编号"] == "RPT-LEGACY-001")
        self.assertEqual(legacy_item["归属状态"], "待关联")
        self.assertFalse(legacy_item["归属明确"])
        self.assertTrue(legacy_item["已签收"])
        self.assertTrue(legacy_item["证据"])
        self.assertEqual(legacy_item["门禁资格批次"], None)

        # 没有证据时不硬塞给任何一批：按批过滤不会把它算成甲乙任一批的依据
        self.assertNotIn(
            "RPT-LEGACY-001",
            [item["报告编号"] for item in self.testing.attribution_ledger(self.batch_a)],
        )

        # 历史报告不提供甲批的检测门禁资格
        self.assertEqual(
            [e["报告编号"] for e in self.testing.reports_for_batch(self.batch_a)["evidence"]],
            [],
        )
        self.assertFalse(pipeline.get_gate_detail(self.batch_a)["passed"])

    def test_reassign_pending_report_makes_it_eligible(self):
        """待关联报告经品控明确归属后可提供门禁资格，并保留首次签收事实。"""
        legacy, errors = self.testing.create_entry({
            "农残项目": "ND 合格",
            "检测机构": "历史检测所",
            "报告编号": "RPT-LEGACY-002",
            "签发日期": "2026-08-01",
        })
        self.assertEqual(errors, [], errors)
        self.sign(legacy)

        corrected, message = self.testing.reassign_attribution(
            int(legacy["id"]), self.batch_a, operator="品控", reason="补录批次")
        self.assertIsNotNone(corrected, message)
        self.assertEqual(corrected["status"], "已确认")
        self.assertEqual(corrected["归属变更历史"][0]["to"], self.batch_a)

        detail = pipeline.get_gate_detail(self.batch_a)
        self.assertTrue(detail["passed"], detail["message"])
        self.assertEqual(detail["evidence"][0]["报告编号"], "RPT-LEGACY-002")


class TestIdempotentReplayAndReceipt(AttributionScenarioBase):
    def test_same_request_id_does_not_create_second_downstream(self):
        """同一次推进重交不生成第二条下游记录，回执/依据保持一致。"""
        self.sign(self.report_a)
        request_id = "REQ-IDEM-A"
        before = len(store.rows("withering"))

        first, msg_first = self.advance_a(request_id=request_id)
        self.assertIsNotNone(first, msg_first)
        self.assertIn("本次签收依据", msg_first)
        after_first = len(store.rows("withering"))
        self.assertEqual(after_first, before + 1)

        second, msg_second = self.advance_a(request_id=request_id)
        self.assertIsNotNone(second, msg_second)
        self.assertEqual(second["id"], first["id"])
        self.assertIn("幂等", msg_second)
        self.assertIn("RPT-JIA-001", msg_second)
        self.assertEqual(len(store.rows("withering")), before + 1)

    def test_lost_first_response_replay_checks_report_correction_and_draft(self):
        """首次回应丢失：用原请求重提，回查报告更正与实际草稿。"""
        self.sign(self.report_a)
        request_id = "REQ-LOST-A"

        detail = pipeline.gate_check_with_receipt(
            self.batch_a, current_module="picking", current_entry_id=1,
            request_id=request_id)
        self.assertTrue(detail["passed"])
        # 草稿实际已在服务端落库，但客户端没收到回应
        draft, message = self.advance_a(request_id=request_id,
                                        gate_receipt_id=detail["receipt_id"])
        self.assertIsNotNone(draft, message)
        self.assertEqual(draft["签收依据"][0]["报告编号"], "RPT-JIA-001")

        count_after = len(store.rows("withering"))

        # 客户端拿原请求重提：应回查草稿真实出处，不再新增
        replay, replay_msg = self.advance_a(request_id=request_id,
                                            gate_receipt_id=detail["receipt_id"])
        self.assertIsNotNone(replay, replay_msg)
        self.assertEqual(replay["id"], draft["id"])
        self.assertIn("RPT-JIA-001", replay_msg)
        self.assertEqual(len(store.rows("withering")), count_after)

        # 已生成草稿保持当时真实出处：即使此后报告改批也不改写
        self.testing.reassign_attribution(int(self.report_a["id"]), self.batch_b,
                                          operator="品控", reason="事后更正")
        stored = store.find("withering", int(draft["id"]))
        self.assertEqual(stored["签收依据"][0]["报告编号"], "RPT-JIA-001")
        self.assertEqual(stored["签收依据"][0]["batch_no"], self.batch_a)

        record = store.get_request(request_id)
        self.assertEqual(record["status"], "succeeded")
        self.assertEqual(record["entry_id"], draft["id"])
        self.assertEqual(record["evidence"][0]["报告编号"], "RPT-JIA-001")


class TestCrashRecovery(AttributionScenarioBase):
    def test_request_pending_but_draft_already_written_returns_same_draft(self):
        """服务端已写草稿但请求未收尾（回应丢失）：按原请求重提只返回同一草稿。"""
        self.sign(self.report_a)
        request_id = "REQ-CRASH-A"

        receipt = pipeline.gate_check_with_receipt(
            self.batch_a, current_module="picking", current_entry_id=1,
            request_id=request_id)
        self.assertTrue(receipt["passed"])

        before = len(store.rows("withering"))
        draft, msg = self.advance_a(request_id=request_id,
                                    gate_receipt_id=receipt["receipt_id"])
        self.assertIsNotNone(draft, msg)

        # 重演“请求还停在 pending、草稿其实已经落库”的现场
        store.update_request(request_id, status="pending", entry_id=None,
                             entry_module=None, finished_at=None)

        replay, replay_msg = self.advance_a(request_id=request_id)
        self.assertIsNotNone(replay, replay_msg)
        self.assertEqual(replay["id"], draft["id"])
        self.assertIn("已办成", replay_msg)
        self.assertIn("RPT-JIA-001", replay_msg)
        self.assertEqual(len(store.rows("withering")), before + 1)
        self.assertEqual(store.get_request(request_id)["status"], "succeeded")


if __name__ == "__main__":
    unittest.main()
