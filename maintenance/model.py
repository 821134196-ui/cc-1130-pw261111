"""领域模型。

语义约定
========
* 时间按离散槽位（slot）计量，当晚窗口为 ``[0, window_slots)``。
* 每个机房有可用性下限：任意槽位上，因维护或故障而下线的设备数不得超过
  ``Site.max_down``。
* 一个维护计划（Job，面向一个设备组）由若干有序段（Segment）组成：
  - 普通段（atomic=False）可在任意槽边界暂停——槽边界即安全停点；未完成
    的部分允许换天续做，已完成的槽位固定不重排。
  - 原子段（atomic=True）一旦开始就必须连续运行到段尾这个安全停点，
    窗口内做不完就不得开始。
* 段在执行槽位内使其 ``down_device_ids`` 中的设备下线；人员按技能匹配，
  每人每槽最多执行一个段。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Device:
    id: str
    name: str
    site_id: str


@dataclass(frozen=True)
class Site:
    id: str
    name: str
    max_down: int  # 可用性下限：同一槽位允许下线的最大设备数


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    skill: str


@dataclass(frozen=True)
class Segment:
    id: str
    job_id: str
    order: int          # 段在计划内的次序，从 0 开始
    duration: int       # 总槽位数
    skill: str          # 所需人员技能
    down_device_ids: tuple[str, ...]  # 执行期间下线的设备
    atomic: bool = False


@dataclass(frozen=True)
class Job:
    id: str
    name: str
    site_id: str
    segments: tuple[Segment, ...]

    def __post_init__(self) -> None:
        orders = [s.order for s in self.segments]
        if orders != list(range(len(self.segments))):
            raise ValueError(f"作业 {self.id} 的段次序必须连续且从 0 开始")
        if sum(1 for s in self.segments if s.atomic) > 1:
            raise ValueError(f"作业 {self.id} 至多包含一条原子段")


@dataclass(frozen=True)
class Progress:
    """历史进度：已完成的槽位固定，不参与重排。"""

    segment_id: str
    done_slots: int


@dataclass(frozen=True)
class Scenario:
    name: str
    sites: tuple[Site, ...]
    devices: tuple[Device, ...]
    persons: tuple[Person, ...]
    jobs: tuple[Job, ...]
    nominal_window_slots: int
    window_slots: int                          # 扰动后的实际窗口
    unavailable_person_ids: tuple[str, ...]    # 当晚不可用人员
    persistent_down_device_ids: tuple[str, ...]  # 意外下线、整晚不可用的设备
    progress: tuple[Progress, ...]

    def __post_init__(self) -> None:
        if self.window_slots > self.nominal_window_slots:
            raise ValueError("实际窗口不能长于名义窗口")
