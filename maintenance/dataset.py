"""可穷举的小数据集。

布局
====
机房 Alpha：4 台设备 A1..A4，可用性下限 max_down=1（任一槽位最多 1 台下线）。
机房 Bravo：3 台设备 B1..B3，可用性下限 max_down=2。

人员
----
P1 电气技能（elec），P2 网络技能（net）。扰动场景中 P2 当晚不可用。

维护计划（设备组）
------------------
J1（Alpha，三段，顺序 S1 -> S2 -> S3）
  S1 普通段 1 槽，elec，下线 A1
  S2 普通段 1 槽，elec，下线 A2
  S3 普通段 1 槽，net， 下线 A3
J2（Bravo，两段，S1 -> S2）
  S1 普通段 2 槽，elec，下线 B1（可在槽边界暂停、换天）
  S2 原子段 3 槽，net，下线 B2——一旦开始必须连续做到段尾；缩短后的
     2 槽窗口放不下整条原子段
J3（Alpha，一段）
  S1 普通段 2 槽，elec，下线 A4；当晚之前已完成 1 槽（固定不重排）

名义窗口 6 槽。扰动场景：窗口临时缩短为 2 槽、P2 不可用、关键设备 A3 意外
下线（整晚持续占用 Alpha 的下线额度）。
"""

from __future__ import annotations

from .model import Device, Job, Person, Progress, Scenario, Segment, Site


def _sites() -> tuple[Site, ...]:
    return (
        Site("alpha", "机房 Alpha", max_down=1),
        Site("bravo", "机房 Bravo", max_down=2),
    )


def _devices() -> tuple[Device, ...]:
    return (
        Device("A1", "Alpha-1 号设备", "alpha"),
        Device("A2", "Alpha-2 号设备", "alpha"),
        Device("A3", "Alpha-3 号设备（关键）", "alpha"),
        Device("A4", "Alpha-4 号设备", "alpha"),
        Device("B1", "Bravo-1 号设备", "bravo"),
        Device("B2", "Bravo-2 号设备", "bravo"),
        Device("B3", "Bravo-3 号设备", "bravo"),
    )


def _persons() -> tuple[Person, ...]:
    return (
        Person("P1", "电气工程师 P1", "elec"),
        Person("P2", "网络工程师 P2", "net"),
    )


def _jobs() -> tuple[Job, ...]:
    j1 = Job(
        "J1",
        "Alpha 设备组维护",
        "alpha",
        (
            Segment("J1.S1", "J1", 0, 1, "elec", ("A1",)),
            Segment("J1.S2", "J1", 1, 1, "elec", ("A2",)),
            Segment("J1.S3", "J1", 2, 1, "net", ("A3",)),
        ),
    )
    j2 = Job(
        "J2",
        "Bravo 设备组维护",
        "bravo",
        (
            Segment("J2.S1", "J2", 0, 2, "elec", ("B1",)),
            Segment("J2.S2", "J2", 1, 3, "net", ("B2",), atomic=True),
        ),
    )
    j3 = Job(
        "J3",
        "Alpha 四号设备检修",
        "alpha",
        (Segment("J3.S1", "J3", 0, 2, "elec", ("A4",)),),
    )
    return j1, j2, j3


def nominal_scenario() -> Scenario:
    """无扰动基线：完整 6 槽窗口、两人在岗、无意外下线。"""

    return Scenario(
        name="基线（无扰动）",
        sites=_sites(),
        devices=_devices(),
        persons=_persons(),
        jobs=_jobs(),
        nominal_window_slots=6,
        window_slots=6,
        unavailable_person_ids=(),
        persistent_down_device_ids=(),
        progress=(Progress("J3.S1", done_slots=1),),
    )


def disturbed_scenario() -> Scenario:
    """当晚扰动场景：窗口缩短到 3 槽、P2 不可用、A3 意外下线。"""

    return Scenario(
        name="扰动场景（窗口缩短 / 人员不可用 / 关键设备下线）",
        sites=_sites(),
        devices=_devices(),
        persons=_persons(),
        jobs=_jobs(),
        nominal_window_slots=6,
        window_slots=2,
        unavailable_person_ids=("P2",),
        persistent_down_device_ids=("A3",),
        progress=(Progress("J3.S1", done_slots=1),),
    )
