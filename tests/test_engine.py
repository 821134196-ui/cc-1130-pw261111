"""穷举性质与硬约束测试。"""

import unittest
from dataclasses import replace

from maintenance.dataset import disturbed_scenario, nominal_scenario
from maintenance.engine import (
    Index,
    blocking_reasons,
    enumerate_schedules,
    validate_schedule,
)
from maintenance.analyze import analyze


class DisturbedScenarioTests(unittest.TestCase):
    def setUp(self):
        self.scenario = disturbed_scenario()
        self.solutions, self.nodes = enumerate_schedules(self.scenario)

    def test_exhaustive_set_matches_hand_count(self):
        # 2 槽窗口、只有 P1 可用：每个槽只能空闲或做 J2.S1，
        # 合法排法 = 空闲/空闲、工作/空闲、空闲/工作、工作/工作，共 4 份
        self.assertEqual(len(self.solutions), 4)

    def test_every_solution_passes_independent_validator(self):
        for i, s in enumerate(self.solutions):
            with self.subTest(solution=i):
                self.assertEqual(validate_schedule(self.scenario, s), [])

    def test_alpha_floor_never_violated(self):
        # A3 持续下线已占满 Alpha 的 max_down=1：没有任何排法能安排 Alpha 段
        for s in self.solutions:
            self.assertFalse(
                {a.segment_id for slot in s.assignments for a in slot}
                & {"J1.S1", "J1.S2", "J1.S3", "J3.S1"}
            )

    def test_hard_block_reasons_cover_all_five_classes(self):
        expected = {
            "J1.S1": ["AVAIL"],
            "J1.S2": ["AVAIL", "ORDER"],
            "J1.S3": ["DOWN", "CREW", "ORDER"],
            "J2.S2": ["CREW", "WINDOW", "ORDER"],
            "J3.S1": ["AVAIL"],
        }
        for seg_id, want in expected.items():
            with self.subTest(segment=seg_id):
                self.assertEqual(blocking_reasons(self.scenario, seg_id), want)

    def test_j2s1_is_the_only_action_possible_tonight(self):
        anywhere = set()
        for s in self.solutions:
            anywhere |= s.used_segment_ids()
        self.assertEqual(anywhere, {"J2.S1"})

    def test_cross_check_clean(self):
        result = analyze(self.scenario)
        self.assertEqual(result["cross_check"], [])
        self.assertEqual(result["validation_errors"], [])

    def test_historical_progress_is_fixed(self):
        # J3.S1 原本 2 槽，已完成 1 槽；任何排法的剩余量都不得超过 1
        for s in self.solutions:
            self.assertLessEqual(s.end_remaining["J3.S1"], 1)
        idx = Index.build(self.scenario)
        self.assertEqual(idx.initial_remaining["J3.S1"], 1)


class NominalScenarioTests(unittest.TestCase):
    def setUp(self):
        self.scenario = nominal_scenario()

    def test_all_work_can_finish_in_window(self):
        solutions, _ = enumerate_schedules(self.scenario)
        self.assertTrue(any(
            all(rem == 0 for rem in s.end_remaining.values())
            for s in solutions
        ))

    def test_chosen_schedule_finishes_everything(self):
        result = analyze(self.scenario)
        self.assertTrue(
            all(rem == 0 for rem in result["chosen"].end_remaining.values())
        )
        self.assertEqual(result["cross_check"], [])

    def test_atomic_segment_runs_contiguously_in_every_solution(self):
        solutions, _ = enumerate_schedules(self.scenario)
        for s in solutions:
            slots = s.active_segment_slots().get("J2.S2")
            if slots:
                self.assertEqual(slots, tuple(range(slots[0], slots[0] + 3)))

    def test_order_only_reason_does_not_hard_block(self):
        # 基线中 J2.S2 仅报 ORDER（前置 J2.S1 未完成），但存在可行排法
        self.assertEqual(blocking_reasons(self.scenario, "J2.S2"), ["ORDER"])
        result = analyze(self.scenario)
        row = next(r for r in result["reports"] if r.segment_id == "J2.S2")
        self.assertEqual(row.classification, "TONIGHT")


class AtomicSafetyTests(unittest.TestCase):
    def test_atomic_cannot_start_when_window_too_short(self):
        scenario = disturbed_scenario()
        solutions, _ = enumerate_schedules(scenario)
        for s in solutions:
            self.assertNotIn(
                "J2.S2",
                {a.segment_id for slot in s.assignments for a in slot},
            )

    def test_atomic_allowed_when_window_fits(self):
        # 前置 J2.S1 需 2 槽，原子段 J2.S2 需连续 3 槽：窗口至少 5 槽才放得下
        scenario = replace(disturbed_scenario(), window_slots=5)
        # P2 仍不可用 -> 仍被 CREW 挡住；放开 P2 后原子段应可出现
        scenario = replace(scenario, unavailable_person_ids=())
        solutions, _ = enumerate_schedules(scenario)
        self.assertTrue(any(
            "J2.S2" in s.active_segment_slots() for s in solutions
        ))
        # 且任何出现都必须连续到段尾
        for s in solutions:
            slots = s.active_segment_slots().get("J2.S2")
            if slots:
                self.assertEqual(slots, tuple(range(slots[0], slots[0] + 3)))


class SoftDeferTests(unittest.TestCase):
    """合成场景：窗口仅 1 槽，两个互相独立的 elec 段抢同一个人。

    两段都没有硬阻挡，但只有一段能进当晚窗口，另一段必须作为软决策换天。
    """

    def build(self):
        base = disturbed_scenario()
        return replace(
            base,
            window_slots=1,
            unavailable_person_ids=("P2",),
            persistent_down_device_ids=(),  # 解除 Alpha 故障
        )

    def test_one_action_deferred_but_not_hard_blocked(self):
        result = analyze(self.build())
        by_id = {r.segment_id: r for r in result["reports"]}
        # J1.S1 与 J3.S1 均无硬阻挡原因
        self.assertEqual(by_id["J1.S1"].reasons, ())
        self.assertEqual(by_id["J3.S1"].reasons, ())
        classes = {by_id["J1.S1"].classification,
                   by_id["J3.S1"].classification}
        self.assertIn("TONIGHT", classes)
        self.assertIn("DEFERRED", classes)
        self.assertEqual(result["cross_check"], [])


class FloorBreachTests(unittest.TestCase):
    def test_down_device_report_blocks_alpha_work(self):
        scenario = disturbed_scenario()
        for seg_id in ("J1.S1", "J1.S2", "J3.S1"):
            self.assertIn("AVAIL", blocking_reasons(scenario, seg_id))


if __name__ == "__main__":
    unittest.main(verbosity=2)
