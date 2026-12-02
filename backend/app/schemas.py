"""请求/响应 Schema。本地时间输入只含日期与当日分钟（无浏览器时区）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class LocalTimeInput(BaseModel):
    """作者在某个虚构时区里看到的本地墙钟时间。

    choice 仅在反解出两个实际时刻时使用："earlier"=早一次（UTC 较小），
    "later"=晚一次；也可直接传候选 utc_min 整数。零解时服务端拒绝。
    """

    date: str = Field(description="本地日期 YYYY-MM-DD（虚构偏移表轴）")
    minute_of_day: int = Field(ge=0, lt=1440, description="当日分钟 0..1439")
    choice: Literal["earlier", "later"] | int | None = None


class RegisterRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_.\-]+$")
    display_name: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=6, max_length=200)


class LoginRequest(BaseModel):
    username: str
    password: str


class CalendarCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    color: str = Field(default="#4f6ef7", max_length=16)


class CalendarUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    color: str | None = Field(default=None, max_length=16)
    is_visible: bool | None = None


class EventCreate(BaseModel):
    calendar_id: int
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=10000)
    created_zone_id: str
    start: LocalTimeInput
    end: LocalTimeInput
    operation_id: str | None = None


class EventUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10000)
    calendar_id: int | None = None
    created_zone_id: str | None = None
    start: LocalTimeInput | None = None
    end: LocalTimeInput | None = None
    # 拖拽调整结束手柄时可直接给 UTC 整数分钟（服务端据此核正时长）；
    # 表单编辑走 start/end 本地反解。二者同时存在时本地字段优先。
    start_utc_min: int | None = None
    end_utc_min: int | None = None
    expected_revision: int | None = None
    operation_id: str | None = None


class EventMove(BaseModel):
    """拖拽移动：给出落点的 UTC 起始分钟；默认保留事件原 UTC 持续分钟。"""

    start_utc_min: int
    duration_min: int | None = None
    expected_revision: int | None = None
    operation_id: str | None = None


class ResolveLocalRequest(BaseModel):
    zone_id: str
    date: str
    minute_of_day: int = Field(ge=0, lt=1440)


# ---------------------------------------------------------------------------
# 有限周期系列
# ---------------------------------------------------------------------------

class SeriesRuleInput(BaseModel):
    """系列规则五要素 + 固定 UTC 时长 + 两解策略。"""

    anchor_date: str = Field(description="锚定本地日期 YYYY-MM-DD（其星期必须在 weekdays 内）")
    anchor_minute: int = Field(ge=0, lt=1440, description="锚定当日墙钟分钟，如 09:00=540")
    zone_id: str
    interval_weeks: int = Field(ge=1, description="每隔正整数周")
    weekdays: list[int] = Field(min_length=1, description="ISO 星期集合 1..7")
    occurrence_count: int = Field(ge=1, description="正整数次数（含零解跳过/取消的候选）")
    ambiguity_policy: Literal["earlier", "later"] = "earlier"
    duration_min: int = Field(ge=1, description="固定 UTC 持续分钟数")


class SeriesCreate(BaseModel):
    calendar_id: int
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=10000)
    rule: SeriesRuleInput
    operation_id: str | None = None


class SeriesRevisionPreviewRequest(BaseModel):
    """改全系列前的预览请求：只给新规则，服务端返回旧→新对应关系。"""

    rule: SeriesRuleInput


class SeriesRevisionCreate(BaseModel):
    """改全系列：新规则 + 对旧例外的明确处置（先看预览再确认）。"""

    rule: SeriesRuleInput
    carry_exceptions: bool = Field(
        description="True=按预览对应关系保留可携带例外；False=清除全部旧例外"
    )
    preview_token: str = Field(description="预览接口返回的 token，服务端复核对应关系未变")
    expected_revision: int | None = None
    operation_id: str | None = None


class InstanceReschedule(BaseModel):
    """单次改期：以原实例键覆盖为新的 UTC 区间（新日期不作键）。"""

    new_start_utc_min: int
    new_end_utc_min: int
    note: str = Field(default="", max_length=2000)
    expected_revision: int | None = None
    operation_id: str | None = None


class InstanceCancel(BaseModel):
    """单次取消：保存墓碑。"""

    note: str = Field(default="", max_length=2000)
    expected_revision: int | None = None
    operation_id: str | None = None


class OffsetChangePreviewRequest(BaseModel):
    """偏移资料变更预览：给出假设的新偏移段（不立即落库）。"""

    segments: list[dict]
    from_local_min: int | None = None


class OperationQueryResponse(BaseModel):
    operation_id: str
    kind: str
    status_code: int
    response: dict | list | None = None
