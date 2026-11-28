"""调度引擎：可行性转移、DFS 穷举、原因归类与独立校验。

穷举状态按槽位推进，每个槽位为每位可用人员选择一个可执行的段或空闲；
段选择函数是规划器与原因归类共用的同一套硬约束，避免两套逻辑漂移。

占用网格三类（每槽一个集合）：
* down_grid[u]   ：槽 u 因普通段（非原子）而下线的设备
* reserved_grid[u]：槽 u 因原子段而预占的设备与人员
* busy_grid[u]   ：槽 u 已被分派任务的人员
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import Job, Scenario, Segment

# 原因编码与展示优先级（数值越小越根本）
REASON_ORDER = ("DOWN", "AVAIL", "CREW", "WINDOW", "ORDER")
REASON_TEXT = {
    "DOWN": "关键设备意外下线，设备/资源不可用",
    "AVAIL": "机房可用性下限：该槽位下线设备数将超过上限",
    "CREW": "无具备所需技能且当晚可用的人员",
    "WINDOW": "原子段剩余工作量超过窗口余量，开始后无法运行到安全停点",
    "ORDER": "前置段尚未完成，计划次序不允许跳过",
}


@dataclass(frozen=True)
class Assignment:
    person_id: str
    job_id: str
    segment_id: str
    remaining_before: int  # 该槽执行前的段剩余槽数


@dataclass(frozen=True)
class Schedule:
    """一份完整的当晚排法。

    assignments 每槽记录"本槽启动"的分派；原子段只在起始槽出现一次，
    其完整连续区间记录在 atomic_spans（seg_id -> (start, end_exclusive)）。
    """

    assignments: tuple[tuple[Assignment, ...], ...]
    end_remaining: dict[str, int]
    atomic_spans: dict[str, tuple[int, int]]

    def work_slots(self) -> int:
        # 普通段：每条 Assignment 占 1 槽；原子段：按完整连续区间计槽
        regular = sum(
            1 for slot in self.assignments for a in slot
            if a.segment_id not in self.atomic_spans
        )
        atomic = sum(end - start for start, end in self.atomic_spans.values())
        return regular + atomic

    def active_segment_slots(self) -> dict[str, tuple[int, ...]]:
        """段 id -> 其实际占用（含原子段预占）的槽位元组。"""

        out: dict[str, list[int]] = {}
        for t, slot in enumerate(self.assignments):
            for a in slot:
                out.setdefault(a.segment_id, []).append(t)
        for seg_id, (start, end) in self.atomic_spans.items():
            out[seg_id] = list(range(start, end))
        return {k: tuple(v) for k, v in out.items()}

    def finished_segment_ids(self) -> frozenset[str]:
        return frozenset(sid for sid, rem in self.end_remaining.items() if rem == 0)

    def used_segment_ids(self) -> frozenset[str]:
        return frozenset(a.segment_id for slot in self.assignments for a in slot)


@dataclass
class Index:
    scenario: Scenario
    site_by_id: dict[str, object]
    site_of_device: dict[str, str]
    segment_by_id: dict[str, Segment]
    job_of_segment: dict[str, Job]
    initial_remaining: dict[str, int]
    segments_by_job: dict[str, tuple[Segment, ...]]
    available_persons: tuple[object, ...]

    @classmethod
    def build(cls, scenario: Scenario) -> "Index":
        site_by_id = {s.id: s for s in scenario.sites}
        site_of_device = {d.id: d.site_id for d in scenario.devices}
        segment_by_id: dict[str, Segment] = {}
        job_of_segment: dict[str, Job] = {}
        segments_by_job: dict[str, tuple[Segment, ...]] = {}
        for job in scenario.jobs:
            segments_by_job[job.id] = job.segments
            for seg in job.segments:
                segment_by_id[seg.id] = seg
                job_of_segment[seg.id] = job
        done = {p.segment_id: p.done_slots for p in scenario.progress}
        initial_remaining = {
            seg.id: max(seg.duration - done.get(seg.id, 0), 0)
            for seg in segment_by_id.values()
        }
        blocked = set(scenario.unavailable_person_ids)
        available_persons = tuple(p for p in scenario.persons if p.id not in blocked)
        return cls(
            scenario,
            site_by_id,
            site_of_device,
            segment_by_id,
            job_of_segment,
            initial_remaining,
            segments_by_job,
            available_persons,
        )


def _eligible_segments(
    idx: Index,
    remaining: dict[str, int],
    person: object,
    t: int,
    down_grid: list[set[str]],
    reserved_grid: list[set[str]],
    busy_grid: list[set[str]],
) -> list[Segment]:
    """返回该人员在槽位 t 可启动的所有段（空闲是另一个隐含选项）。"""

    scenario = idx.scenario
    persistent_down = set(scenario.persistent_down_device_ids)
    if person.id in busy_grid[t]:
        return []
    out: list[Segment] = []
    for job in scenario.jobs:
        # 找到当前未完成的第一个段；其后的段受 ORDER 约束，不参与选择
        head: Segment | None = None
        for seg in idx.segments_by_job[job.id]:
            if remaining[seg.id] > 0:
                head = seg
                break
        if head is None or head.skill != person.skill:
            continue
        rem = remaining[head.id]
        if head.atomic:
            if rem > scenario.window_slots - t:
                continue  # WINDOW：原子段无法在窗口内做到安全停点
            span = range(t, t + rem)
        else:
            span = range(t, t + 1)
        devs = set(head.down_device_ids)
        if devs & persistent_down:
            continue  # DOWN：设备本身意外下线
        blocked = False
        for u in span:
            if person.id in busy_grid[u]:
                blocked = True  # CREW：人员在后续槽位已被原子段占用
                break
            occupied = down_grid[u] | reserved_grid[u]
            if devs & occupied:
                blocked = True  # 同一设备不能同时被两段维护
                break
            site_id = job.site_id
            site_down = {d for d in occupied if idx.site_of_device[d] == site_id}
            limit = idx.site_by_id[site_id].max_down
            persistent_here = {
                d for d in persistent_down
                if idx.site_of_device[d] == site_id
            }
            if len(site_down | devs | persistent_here) > limit:
                blocked = True  # AVAIL：机房可用性下限
                break
        if not blocked:
            out.append(head)
    return out


def enumerate_schedules(scenario: Scenario) -> tuple[list[Schedule], int]:
    """穷举当晚所有可行排法，返回 (排法列表, DFS 节点数)。"""

    idx = Index.build(scenario)
    w = scenario.window_slots
    down_grid: list[set[str]] = [set() for _ in range(w)]
    reserved_grid: list[set[str]] = [set() for _ in range(w)]
    busy_grid: list[set[str]] = [set() for _ in range(w)]
    persons = idx.available_persons
    solutions: list[Schedule] = []
    nodes = 0

    def check_floors() -> bool:
        persistent = set(scenario.persistent_down_device_ids)
        for t in range(w):
            per_site: dict[str, set[str]] = {}
            for dev in down_grid[t] | reserved_grid[t] | persistent:
                per_site.setdefault(idx.site_of_device[dev], set()).add(dev)
            for site_id, devs in per_site.items():
                if len(devs) > idx.site_by_id[site_id].max_down:
                    return False
        return True

    def emit(remaining: dict[str, int],
             timeline: list[tuple[Assignment, ...]],
             spans: dict[str, tuple[int, int]]) -> None:
        solutions.append(
            Schedule(tuple(timeline), dict(remaining), dict(spans))
        )

    def plan_slot(t: int, pi: int, remaining: dict[str, int],
                  timeline: list[tuple[Assignment, ...]],
                  slot_assign: list[Assignment],
                  spans: dict[str, tuple[int, int]]) -> None:
        nonlocal nodes
        nodes += 1
        if pi == len(persons):
            if not check_floors():
                return
            timeline = timeline + [tuple(slot_assign)]
            if t + 1 == w:
                emit(remaining, timeline, spans)
                return
            plan_slot(t + 1, 0, remaining, timeline, [], spans)
            return
        person = persons[pi]
        # 选项 1：该人员本槽空闲
        plan_slot(t, pi + 1, remaining, timeline, slot_assign, spans)
        # 选项 2：启动一个合格段
        for seg in _eligible_segments(
            idx, remaining, person, t, down_grid, reserved_grid, busy_grid
        ):
            rem = remaining[seg.id]
            assignment = Assignment(person.id, seg.job_id, seg.id, rem)
            new_remaining = dict(remaining)
            if seg.atomic:
                # 一旦开始，设备与人员连续占用到段尾安全停点
                for u in range(t, t + rem):
                    reserved_grid[u].update(seg.down_device_ids)
                    busy_grid[u].add(person.id)
                new_remaining[seg.id] = 0
                new_spans = dict(spans)
                new_spans[seg.id] = (t, t + rem)
                plan_slot(t, pi + 1, new_remaining, timeline,
                          slot_assign + [assignment], new_spans)
                for u in range(t, t + rem):
                    reserved_grid[u].difference_update(seg.down_device_ids)
                    busy_grid[u].discard(person.id)
            else:
                down_grid[t].update(seg.down_device_ids)
                busy_grid[t].add(person.id)
                new_remaining[seg.id] = rem - 1
                plan_slot(t, pi + 1, new_remaining, timeline,
                          slot_assign + [assignment], spans)
                down_grid[t].difference_update(seg.down_device_ids)
                busy_grid[t].discard(person.id)

    plan_slot(0, 0, dict(idx.initial_remaining), [], [], {})
    return solutions, nodes


def best_schedule(solutions: list[Schedule]) -> Schedule:
    """确定性择优：工作槽位最多 -> 完成段最多 -> 动作尽量靠前（字典序）。"""

    def key(s: Schedule):
        flat = tuple(
            (t, a.person_id, a.segment_id)
            for t, slot in enumerate(s.assignments)
            for a in sorted(slot, key=lambda x: x.person_id)
        )
        return (s.work_slots(), len(s.finished_segment_ids()), flat)

    return max(solutions, key=key)


def blocking_reasons(scenario: Scenario, segment_id: str) -> list[str]:
    """独立判定某段今晚无法启动的原因（不依赖某一份具体排法）。

    按 REASON_ORDER 的优先级返回全部命中原因；返回空列表表示至少存在
    一份可行排法能在今晚执行该段（与穷举集合交叉验证）。
    """

    idx = Index.build(scenario)
    seg = idx.segment_by_id[segment_id]
    job = idx.job_of_segment[segment_id]
    remaining = dict(idx.initial_remaining)
    reasons: set[str] = set()

    # ORDER：前面还有未完成段
    for prior in idx.segments_by_job[job.id]:
        if prior.order < seg.order and remaining[prior.id] > 0:
            reasons.add("ORDER")
            break

    # CREW：没有技能匹配且当晚可用的人
    if not any(p.skill == seg.skill for p in idx.available_persons):
        reasons.add("CREW")

    # DOWN：要下线的设备中包含持续故障设备
    persistent = set(scenario.persistent_down_device_ids)
    if set(seg.down_device_ids) & persistent:
        reasons.add("DOWN")

    # WINDOW：原子段剩余量超过整个窗口
    if seg.atomic and remaining[seg.id] > scenario.window_slots:
        reasons.add("WINDOW")

    # AVAIL：机房下线额度被持续故障设备占满后，本段设备无处可放
    site_id = job.site_id
    limit = idx.site_by_id[site_id].max_down
    persistent_here = {
        d for d in persistent if idx.site_of_device[d] == site_id
    }
    if len(persistent_here | set(seg.down_device_ids)) > limit:
        reasons.add("AVAIL")

    return sorted(reasons, key=REASON_ORDER.index)


def validate_schedule(scenario: Scenario, schedule: Schedule) -> list[str]:
    """独立校验器：对穷举结果重新逐条检查硬约束，返回违规描述列表。"""

    idx = Index.build(scenario)
    w = scenario.window_slots
    errors: list[str] = []
    persistent = set(scenario.persistent_down_device_ids)
    busy_person: list[set[str]] = [set() for _ in range(w)]
    down_grid: list[set[str]] = [set(persistent) for _ in range(w)]
    running: dict[str, tuple[int, int]] = {}  # 原子段 -> (start, end_exclusive)

    remaining = dict(idx.initial_remaining)
    for t, slot in enumerate(schedule.assignments):
        for a in slot:
            seg = idx.segment_by_id[a.segment_id]
            person = next((p for p in idx.available_persons
                           if p.id == a.person_id), None)
            if person is None:
                errors.append(f"槽 {t}: 人员 {a.person_id} 不可用")
                continue
            if person.skill != seg.skill:
                errors.append(f"槽 {t}: {a.person_id} 技能不匹配 {seg.id}")
            if a.person_id in busy_person[t]:
                errors.append(f"槽 {t}: 人员 {a.person_id} 重复分派")
            busy_person[t].add(a.person_id)
            if remaining[seg.id] <= 0:
                errors.append(f"槽 {t}: {seg.id} 已完成却再次执行")
            # ORDER：前置段必须已完成
            for prior in idx.segments_by_job[seg.job_id]:
                if prior.order < seg.order and remaining[prior.id] > 0:
                    errors.append(f"槽 {t}: {seg.id} 越过未完成的 {prior.id}")
            if set(seg.down_device_ids) & persistent:
                errors.append(f"槽 {t}: {seg.id} 使用了故障设备")
            if seg.atomic:
                start, end = t, t + remaining[seg.id]
                if end > w:
                    errors.append(f"槽 {t}: 原子段 {seg.id} 越过窗口，无安全停点")
                running[seg.id] = (start, end)
                for u in range(start, end):
                    down_grid[u].update(seg.down_device_ids)
                    if u != t and a.person_id in busy_person[u]:
                        errors.append(f"槽 {u}: 原子段 {seg.id} 人员占用冲突")
                    busy_person[u].add(a.person_id)
                remaining[seg.id] = 0
            else:
                down_grid[t].update(seg.down_device_ids)
                remaining[seg.id] -= 1

    # 原子段连续性：占用区间内每槽设备都必须处于下线状态
    for seg_id, (start, end) in running.items():
        seg = idx.segment_by_id[seg_id]
        for u in range(start, end):
            if not all(d in down_grid[u] for d in seg.down_device_ids):
                errors.append(f"原子段 {seg_id} 在槽 {u} 不连续")

    # 机房可用性下限逐槽检查
    for t in range(w):
        per_site: dict[str, set[str]] = {}
        for dev in down_grid[t]:
            per_site.setdefault(idx.site_of_device[dev], set()).add(dev)
        for site_id, devs in per_site.items():
            limit = idx.site_by_id[site_id].max_down
            if len(devs) > limit:
                errors.append(
                    f"槽 {t}: 机房 {site_id} 下线 {sorted(devs)}，超过上限 {limit}"
                )

    # 历史进度不被重排：结束剩余量不得大于初始剩余量
    for seg_id, initial in idx.initial_remaining.items():
        if schedule.end_remaining[seg_id] > initial:
            errors.append(
                f"{seg_id}: 已完成工作被回退（{initial} -> "
                f"{schedule.end_remaining[seg_id]}）"
            )
    return errors
