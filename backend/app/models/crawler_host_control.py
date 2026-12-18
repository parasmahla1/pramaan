from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CrawlerHostControl(Base):
    __tablename__ = "crawler_host_controls"
    __table_args__ = (
        CheckConstraint("denial_count >= 0", name="denial_count"),
    )

    host: Mapped[str] = mapped_column(String(253), primary_key=True)
    denial_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_denied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    @property
    def is_paused(self) -> bool:
        return self.paused_at is not None and (
            self.resumed_at is None or self.resumed_at < self.paused_at
        )
