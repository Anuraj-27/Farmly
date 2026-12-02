from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('farmer', 'buyer')", name="user_role"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(10))
    display_name: Mapped[str] = mapped_column(String(100))
    login: Mapped[str] = mapped_column(String(100), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, server_default="true")


class LoginSession(Base):
    __tablename__ = "sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    csrf_token: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class Listing(Base):
    __tablename__ = "listings"
    __table_args__ = (
        CheckConstraint("total_kg > 0 AND price_paise > 0", name="listing_positive"),
        CheckConstraint("remaining_kg BETWEEN 0 AND total_kg", name="listing_stock_bounds"),
        CheckConstraint("pickup_start < pickup_end", name="listing_pickup_order"),
        CheckConstraint("status IN ('draft', 'published', 'closed')", name="listing_status"),
        Index("ix_listings_status_pickup_end", "status", "pickup_end"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    farmer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    crop: Mapped[str] = mapped_column(String(80))
    locality: Mapped[str] = mapped_column(String(100))
    notes: Mapped[str] = mapped_column(String(500))
    pickup_instructions: Mapped[str] = mapped_column(String(500))
    pickup_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    pickup_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    total_kg: Mapped[int]
    remaining_kg: Mapped[int]
    price_paise: Mapped[int]
    status: Mapped[str] = mapped_column(String(10), server_default="draft")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


Index("ix_listings_crop_lower", func.lower(Listing.crop))
Index("ix_listings_locality_lower", func.lower(Listing.locality))
