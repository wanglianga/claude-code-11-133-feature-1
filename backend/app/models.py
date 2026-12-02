"""ORM 模型：本地虚构账号、会话、日历、事件、幂等操作记录。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uid() -> str:
    return uuid.uuid4().hex


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    calendars: Mapped[list["Calendar"]] = relationship(
        back_populates="owner", cascade="all, delete-orphan"
    )


class SessionToken(Base):
    __tablename__ = "sessions"

    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class Calendar(Base):
    __tablename__ = "calendars"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_calendar_owner_name"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    color: Mapped[str] = mapped_column(String(16), default="#4f6ef7", nullable=False)
    is_visible: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    owner: Mapped[User] = relationship(back_populates="calendars")
    events: Mapped[list["Event"]] = relationship(
        back_populates="calendar", cascade="all, delete-orphan"
    )


class Event(Base):
    """单次会议。时间以 UTC 整数分钟存储；区间左闭右开且 end > start。"""

    __tablename__ = "events"
    __table_args__ = (
        CheckConstraint("end_utc_min > start_utc_min", name="ck_event_end_after_start"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    uid: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False, default=new_uid)
    calendar_id: Mapped[int] = mapped_column(
        ForeignKey("calendars.id", ondelete="CASCADE"), index=True, nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # 创建时作者使用的虚构时区（仅用于详情回显与创作语境；投影随显示区改变）
    created_zone_id: Mapped[str] = mapped_column(String(64), nullable=False)
    start_utc_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    end_utc_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    duration_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # 种子数据的确定性键（普通用户事件为空），保证 seed 幂等
    seed_key: Mapped[str | None] = mapped_column(String(80), unique=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    calendar: Mapped[Calendar] = relationship(back_populates="events")


class RecurrenceSeries(Base):
    """有限周期系列。规则快照保存在 SeriesRevision；系列只持身份与当前修订指针。"""

    __tablename__ = "recurrence_series"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    uid: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False, default=new_uid)
    calendar_id: Mapped[int] = mapped_column(
        ForeignKey("calendars.id", ondelete="CASCADE"), index=True, nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    current_revision_no: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    revisions: Mapped[list["SeriesRevision"]] = relationship(
        back_populates="series", cascade="all, delete-orphan",
        order_by="SeriesRevision.revision_no",
    )


class SeriesRevision(Base):
    """系列修订：一次规则快照。改全系列 = 新建修订，旧修订保留回包。"""

    __tablename__ = "series_revisions"
    __table_args__ = (
        UniqueConstraint("series_id", "revision_no", name="uq_series_revision_no"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    series_id: Mapped[int] = mapped_column(
        ForeignKey("recurrence_series.id", ondelete="CASCADE"), index=True, nullable=False
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    # 规则五要素 + 固定 UTC 时长 + 两解策略（快照，修订后不可变）
    anchor_date: Mapped[str] = mapped_column(String(10), nullable=False)
    anchor_minute: Mapped[int] = mapped_column(Integer, nullable=False)
    zone_id: Mapped[str] = mapped_column(String(64), nullable=False)
    interval_weeks: Mapped[int] = mapped_column(Integer, nullable=False)
    weekdays: Mapped[str] = mapped_column(String(32), nullable=False)  # 逗号分隔 ISO 星期
    occurrence_count: Mapped[int] = mapped_column(Integer, nullable=False)
    ambiguity_policy: Mapped[str] = mapped_column(String(8), default="earlier", nullable=False)
    duration_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # 创建该修订时源区偏移段签名；偏移资料变更后据此识别需要重新预览
    zone_signature: Mapped[str] = mapped_column(String(32), nullable=False)
    cutover_utc_min: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    series: Mapped[RecurrenceSeries] = relationship(back_populates="revisions")


class SeriesException(Base):
    """单次例外：改期（新 UTC 区间）或取消（墓碑）。

    以永久实例键（系列号+原本地日期时间）挂靠，绝不以新日期为键；
    全系列修订时按候选序号显式迁移或挂起人工处理。
    """

    __tablename__ = "series_exceptions"
    __table_args__ = (
        UniqueConstraint("series_id", "revision_no", "instance_key", name="uq_series_exception_key"),
        CheckConstraint(
            "(kind = 'cancel') OR (new_start_utc_min IS NOT NULL AND new_end_utc_min IS NOT NULL "
            "AND new_end_utc_min > new_start_utc_min)",
            name="ck_exception_reschedule_interval",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    series_id: Mapped[int] = mapped_column(
        ForeignKey("recurrence_series.id", ondelete="CASCADE"), index=True, nullable=False
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    instance_key: Mapped[str] = mapped_column(String(80), nullable=False)
    candidate_no: Mapped[int] = mapped_column(Integer, nullable=False)
    original_local_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # reschedule | cancel
    new_start_utc_min: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    new_end_utc_min: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class RecurrenceInstance(Base):
    """已确认实例的冻结解释（物化路线 + 历史封存）。

    动态路线下未冻结实例按当前偏移表现算；一旦实例被改期/取消或落在
    修订 cutover 之前，其 UTC 解释冻结在此，偏移资料变更也不重算。
    """

    __tablename__ = "recurrence_instances"
    __table_args__ = (
        UniqueConstraint("series_id", "revision_no", "instance_key", name="uq_recurrence_instance_key"),
        CheckConstraint(
            "(status = 'skipped') OR (start_utc_min IS NOT NULL AND end_utc_min IS NOT NULL "
            "AND end_utc_min > start_utc_min)",
            name="ck_recurrence_instance_interval",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    series_id: Mapped[int] = mapped_column(
        ForeignKey("recurrence_series.id", ondelete="CASCADE"), index=True, nullable=False
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    instance_key: Mapped[str] = mapped_column(String(80), nullable=False)
    candidate_no: Mapped[int] = mapped_column(Integer, nullable=False)
    original_local_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # scheduled | skipped
    start_utc_min: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    end_utc_min: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    offset_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    frozen: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class OperationRecord(Base):
    """幂等操作记录：同一 operation_id 的重试返回首次结果；响应未知时可按号查询。"""

    __tablename__ = "operations"

    operation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response_json: Mapped[str] = mapped_column(Text, nullable=False)  # JSON 字符串
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
