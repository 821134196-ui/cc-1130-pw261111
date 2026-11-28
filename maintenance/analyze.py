"""分析与报告：当晚可执行动作、无法塞入窗口的原因、换天清单与交叉对照。"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass

from .engine import (
    REASON_TEXT,
    Index,
    Schedule,
    blocking_reasons,
    best_schedule,
    enumerate_schedules,
    validate_schedule,
)
from .model import Scenario


@dataclass(frozen=True)
class SegmentReport:
    segment_id: str
    job_id: str
    initial_remaining: int
    end_remaining: int
    classification: str  # DONE / TONIGHT / HARD_BLOCKED / DEFERRED
    reasons: tuple[str, ...]
    appears_in_any_schedule: bool


def analyze(scenario: Scenario) -> dict:
    """跑穷举 + 独立原因判定，并做双向交叉对照。"""

    idx = Index.build(scenario)
    solutions, nodes = enumerate_schedules(scenario)
    if not solutions:
        raise RuntimeError("连全空闲排法都不存在，请检查数据集")
    chosen = best_schedule(solutions)
    validation_errors = validate_schedule(scenario, chosen)

    used_anywhere: set[str] = set()
    for s in solutions:
        used_anywhere |= s.used_segment_ids()

    reports: list[SegmentReport] = []
    cross_check: list[str] = []
    for seg_id, initial in idx.initial_remaining.items():
        if initial == 0:
            classification = "DONE"
            reasons: tuple[str, ...] = ()
        else:
            reasons = tuple(blocking_reasons(scenario, seg_id))
            in_any = seg_id in used_anywhere
            in_chosen = seg_id in chosen.used_segment_ids()
            # ORDER 是上下文性原因（前置段可能同窗口先完成）；只有
            # 非 ORDER 原因才构成任何排法都无法执行的硬阻挡。
            hard_reasons = tuple(c for c in reasons if c != "ORDER")
            # 交叉对照：硬阻挡 <=> 不出现在任何可行排法中；
            #          无原因 <=> 一定存在可行排法包含该段
            if hard_reasons and in_any:
                cross_check.append(
                    f"{seg_id}: 存在硬阻挡原因 {list(hard_reasons)}，"
                    f"却出现在可行排法中"
                )
            if not reasons and not in_any:
                cross_check.append(
                    f"{seg_id}: 原因判定为空，却不在任何可行排法中"
                )
            if in_chosen:
                classification = "TONIGHT"
            elif in_any:
                classification = "DEFERRED"
            else:
                classification = "HARD_BLOCKED"
        reports.append(SegmentReport(
            segment_id=seg_id,
            job_id=idx.job_of_segment[seg_id].id,
            initial_remaining=initial,
            end_remaining=chosen.end_remaining[seg_id],
            classification=classification,
            reasons=reasons,
            appears_in_any_schedule=seg_id in used_anywhere,
        ))

    # 穷举集合中每一份排法都必须通过独立校验器
    invalid = [
        (i, errs)
        for i, s in enumerate(solutions)
        if (errs := validate_schedule(scenario, s))
    ]
    if invalid:
        cross_check.append(f"{len(invalid)} 份排法未通过独立校验器")

    return {
        "scenario": scenario,
        "index": idx,
        "solutions": solutions,
        "chosen": chosen,
        "nodes": nodes,
        "reports": reports,
        "validation_errors": validation_errors,
        "cross_check": cross_check,
    }


# --------------------------------------------------------------------------- #
# 文本渲染
# --------------------------------------------------------------------------- #

CLASS_TEXT = {
    "DONE": "已完成（历史工作固定，不重排）",
    "TONIGHT": "当晚执行",
    "HARD_BLOCKED": "无法塞入当晚窗口（硬约束）",
    "DEFERRED": "可做但择优后换天（软决策）",
}


def render_text(result: dict) -> str:
    scenario: Scenario = result["scenario"]
    idx: Index = result["index"]
    chosen: Schedule = result["chosen"]
    lines: list[str] = []
    add = lines.append

    add("=" * 72)
    add(f"场景：{scenario.name}")
    add(f"名义窗口 {scenario.nominal_window_slots} 槽 / 实际窗口 "
        f"{scenario.window_slots} 槽；"
        f"不可用人员：{', '.join(scenario.unavailable_person_ids) or '无'}；"
        f"持续下线设备：{', '.join(scenario.persistent_down_device_ids) or '无'}")
    add("=" * 72)

    # 当晚时间线（原子段按完整连续区间逐槽展开）
    active = chosen.active_segment_slots()
    person_of: dict[str, str] = {}
    for slot in chosen.assignments:
        for a in slot:
            person_of[a.segment_id] = a.person_id
    add("\n【当晚还能做的动作】（择优排法，按槽位）")
    add(f"{'槽位':<6}{'人员':<8}{'段':<10}{'说明'}")
    for t in range(scenario.window_slots):
        rows = [
            sid for sid, slots in sorted(active.items()) if t in slots
        ]
        if not rows:
            add(f"{t:<6}{'-':<8}{'-':<10}空闲（安全停点）")
        for seg_id in rows:
            seg = idx.segment_by_id[seg_id]
            if seg.atomic:
                start, _ = chosen.atomic_spans[seg_id]
                tag = ("原子段启动，连续到段尾" if t == start
                       else "原子段连续执行中（不可停）")
            else:
                tag = "普通段，槽边界可停"
            add(f"{t:<6}{person_of[seg_id]:<8}{seg_id:<10}"
                f"下线 {','.join(seg.down_device_ids)}（{tag}）")
    add(f"工作槽位合计：{chosen.work_slots()}；"
        f"当晚完成段：{sorted(chosen.finished_segment_ids()) or '无'}")

    # 不能塞入窗口的动作与理由
    add("\n【不能硬塞进窗口的动作与理由】")
    add(f"{'段':<10}{'分类':<28}{'原因'}")
    for r in sorted(result["reports"], key=lambda x: x.segment_id):
        if r.classification in ("HARD_BLOCKED", "DEFERRED"):
            hard = [c for c in r.reasons if c != "ORDER"]
            reason_txt = "；".join(
                f"[{c}]{REASON_TEXT[c]}" for c in hard
            ) or "无硬约束阻挡，仅因择优换天"
            if "ORDER" in r.reasons:
                reason_txt += "；[ORDER]（上下文性：前置段同窗口也无法先完成）"
            add(f"{r.segment_id:<10}{CLASS_TEXT[r.classification]:<26}{reason_txt}")

    # 换天清单（未开始动作允许换天；含当晚只做了一部分的普通段）
    add("\n【允许换天的未完成动作】")
    add(f"{'段':<10}{'当晚后剩余':<12}{'备注'}")
    for r in sorted(result["reports"], key=lambda x: x.segment_id):
        if r.end_remaining > 0:
            note = "硬阻挡解除后另排" if r.classification == "HARD_BLOCKED" \
                else "普通段可在安全停点暂停后续做"
            add(f"{r.segment_id:<10}{r.end_remaining:<12}{note}")

    # 穷举对照
    add("\n【与可穷举小数据集的对照】")
    add(f"DFS 节点数：{result['nodes']}；可行排法总数：{len(result['solutions'])}")
    for r in sorted(result["reports"], key=lambda x: x.segment_id):
        flag = "是" if r.appears_in_any_schedule else "否"
        add(f"  {r.segment_id}: 原因判定={list(r.reasons) or '空'}，"
            f"是否出现在任一可行排法中={flag}，分类={r.classification}")
    if result["cross_check"] or result["validation_errors"]:
        add("交叉对照/校验发现问题：")
        for msg in result["cross_check"] + result["validation_errors"]:
            add(f"  ! {msg}")
    else:
        add("双向交叉对照一致：非 ORDER 硬阻挡 ⇔ 不存在任何可行排法；"
        "无原因 ⇔ 存在可行排法；全部排法通过独立校验器。")
    return "\n".join(lines)


def render_json(result: dict) -> str:
    scenario: Scenario = result["scenario"]
    chosen: Schedule = result["chosen"]
    payload = {
        "scenario": scenario.name,
        "window_slots": scenario.window_slots,
        "exhaustive_solution_count": len(result["solutions"]),
        "dfs_nodes": result["nodes"],
        "chosen": {
            "timeline": [
                [asdict(a) for a in sorted(slot, key=lambda x: x.person_id)]
                for slot in chosen.assignments
            ],
            "atomic_spans": chosen.atomic_spans,
            "active_slots": chosen.active_segment_slots(),
            "end_remaining": chosen.end_remaining,
            "work_slots": chosen.work_slots(),
            "finished_segments": sorted(chosen.finished_segment_ids()),
        },
        "segments": [asdict(r) for r in sorted(
            result["reports"], key=lambda x: x.segment_id)],
        "cross_check": result["cross_check"],
        "validation_errors": result["validation_errors"],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)
