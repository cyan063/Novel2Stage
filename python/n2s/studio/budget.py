"""预算、预估与隐私确认（设计文档 6.16.4）。

- 生图单价由作者手填，缺少单价时保留未知状态；任务完成后优先采用人民币回执。
- 预算分全局月预算与作品预算；任一超限即阻止新任务提交，已在运行的任务由
  ``LLMClient.max_cost_cny`` 作硬上限兜底，两者互不替代。
- 隐私：向 locality=remote 的后端首次发送内容前必须有确认记录；作品可锁定“仅本地”，
  锁定后任何 remote 后端一律拒绝。该检查位于 ``PrivacyBlocked`` 之前，不绕过它。
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

CURRENCY = "CNY"
DEFAULT_UNIT_PRICES: dict[str, float | None] = {
    "text": 2.0,
    "image": None,
    "music": 0.3,
    "voice": 0.02,
}
TEXT_CHARS_PER_UNIT = 1_000_000.0


class BudgetBlocked(RuntimeError):
    """预估或已用花费将超过预算。"""

    def __init__(self, message: str, *, scope: str, limit: float, projected: float) -> None:
        super().__init__(message)
        self.scope = scope
        self.limit = limit
        self.projected = projected


class RemoteNotConfirmed(PermissionError):
    """首次向远程后端发送内容前，尚无作者确认。"""

    def __init__(self, capability: str, backend_id: str) -> None:
        super().__init__(f"remote backend not confirmed: {capability}/{backend_id}")
        self.capability = capability
        self.backend_id = backend_id


class LocalOnlyViolation(PermissionError):
    """作品已锁定“仅本地”，但任务需要远程后端。"""


def month_key(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y-%m")


@dataclass
class Estimate:
    """一次任务的预估。"""

    capability: str
    units: float
    unit_price: float | None
    amount: float | None
    cached_units: float = 0.0
    note: str = "估算"

    def to_dict(self) -> dict[str, Any]:
        return {
            "capability": self.capability,
            "units": round(self.units, 3),
            "unit_price": self.unit_price,
            "amount": round(self.amount, 4) if self.amount is not None else None,
            "cached_units": round(self.cached_units, 3),
            "note": self.note,
            "currency": CURRENCY,
        }


def estimate_cost(
    capability: str,
    units: float,
    unit_prices: dict[str, float],
    *,
    cached_units: float = 0.0,
) -> Estimate:
    """估算花费。``cached_units`` 为命中缓存、不计费的单位数。

    文本能力的 ``units`` 为字数，单价按“元/百万字”折算；其余按个数。
    """
    price = unit_prices.get(capability, DEFAULT_UNIT_PRICES.get(capability, 0.0))
    billable = max(0.0, float(units) - max(0.0, float(cached_units)))
    divisor = TEXT_CHARS_PER_UNIT if capability == "text" else 1.0
    amount = billable * price / divisor if price is not None else None
    return Estimate(
        capability=capability,
        units=float(units),
        unit_price=price,
        amount=amount if billable else 0.0,
        cached_units=float(cached_units),
        note="未设置生图单价，费用未知" if billable and price is None else "估算",
    )


@dataclass
class Ledger:
    """花费账本。持久化形态为纯 JSON，未知字段保留。"""

    months: dict[str, float] = field(default_factory=dict)
    works: dict[str, float] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Ledger":
        data = data or {}
        known = {"months", "works"}
        return cls(
            months={str(k): float(v) for k, v in dict(data.get("months", {})).items()},
            works={str(k): float(v) for k, v in dict(data.get("works", {})).items()},
            extra={k: v for k, v in data.items() if k not in known},
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.extra,
            "months": {k: round(v, 6) for k, v in self.months.items()},
            "works": {k: round(v, 6) for k, v in self.works.items()},
        }

    def month_spent(self, now: datetime | None = None) -> float:
        return self.months.get(month_key(now), 0.0)

    def work_spent(self, project_id: str) -> float:
        return self.works.get(project_id, 0.0)

    def record(self, project_id: str, amount: float, now: datetime | None = None) -> None:
        amount = max(0.0, float(amount))
        key = month_key(now)
        self.months[key] = self.months.get(key, 0.0) + amount
        self.works[project_id] = self.works.get(project_id, 0.0) + amount


def check_budget(
    ledger: Ledger,
    project_id: str,
    projected: float,
    *,
    global_limit: float | None,
    work_limit: float | None,
    now: datetime | None = None,
) -> None:
    """预估超限、或额度已耗尽（已用 >= 上限）时抛出 ``BudgetBlocked``。

    limit 为 None 或 <=0 表示不限。已耗尽也要阻止：预估为 0 的任务（如读取类）之外，
    凡会花钱的任务在额度用尽后都不应再提交。"""
    if global_limit is not None and global_limit > 0:
        total = ledger.month_spent(now) + projected
        if total > global_limit or ledger.month_spent(now) >= global_limit:
            raise BudgetBlocked(
                f"本月预估花费 {total:.2f} 将超过全局月预算 {global_limit:.2f}",
                scope="global",
                limit=global_limit,
                projected=total,
            )
    if work_limit is not None and work_limit > 0:
        total = ledger.work_spent(project_id) + projected
        if total > work_limit or ledger.work_spent(project_id) >= work_limit:
            raise BudgetBlocked(
                f"本作品预估花费 {total:.2f} 将超过作品预算 {work_limit:.2f}",
                scope="work",
                limit=work_limit,
                projected=total,
            )


def check_privacy(
    *,
    locality: str,
    capability: str,
    backend_id: str,
    local_only: bool,
    confirmed: dict[str, bool],
) -> None:
    """远程后端的隐私闸门。locality 为 local/none 时直接放行。"""
    if locality != "remote":
        return
    if local_only:
        raise LocalOnlyViolation(f"作品已锁定仅本地，不能使用远程后端：{capability}/{backend_id}")
    if not confirmed.get(f"{capability}/{backend_id}", False):
        raise RemoteNotConfirmed(capability, backend_id)


def remaining_for_client(
    ledger: Ledger,
    project_id: str,
    *,
    global_limit: float | None,
    work_limit: float | None,
    now: datetime | None = None,
) -> float | None:
    """计算 ``LLMClient.max_cost_cny`` 应取的硬上限（剩余额度的较小者）；全部不限返回 None。"""
    caps: list[float] = []
    if global_limit is not None and global_limit > 0:
        caps.append(max(0.0, global_limit - ledger.month_spent(now)))
    if work_limit is not None and work_limit > 0:
        caps.append(max(0.0, work_limit - ledger.work_spent(project_id)))
    return min(caps) if caps else None
