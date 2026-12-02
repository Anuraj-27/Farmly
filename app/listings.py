from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, NaiveDatetime, field_validator, model_validator
from sqlalchemy import func, select

from app.models import Listing

KOLKATA = ZoneInfo("Asia/Kolkata")


class DraftFields(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    crop: str = Field(min_length=1, max_length=80)
    locality: str = Field(min_length=1, max_length=100)
    notes: str = Field(max_length=500)
    pickup_instructions: str = Field(min_length=1, max_length=500)
    pickup_start: NaiveDatetime
    pickup_end: NaiveDatetime
    total_kg: int = Field(gt=0, le=2_147_483_647)
    price_rupees: Decimal = Field(gt=0, le=Decimal("21474836.47"), decimal_places=2)

    @field_validator("crop", "locality", "notes", "pickup_instructions")
    @classmethod
    def valid_text(cls, value: str) -> str:
        if "\0" in value:
            raise ValueError("Remove invalid characters.")
        return value

    @field_validator("pickup_start", "pickup_end", mode="before")
    @classmethod
    def valid_local_time(cls, value):
        if not isinstance(value, str) or len(value) != 16 or value[10] != "T":
            raise ValueError("Enter a local date and time to the minute.")
        return value

    @model_validator(mode="after")
    def valid_window(self):
        start = self.pickup_start.replace(tzinfo=KOLKATA)
        end = self.pickup_end.replace(tzinfo=KOLKATA)
        if start >= end:
            raise ValueError("Pickup end must be after pickup start.")
        if start <= datetime.now(UTC):
            raise ValueError("Pickup start must be in the future.")
        return self

    def columns(self):
        return {
            **self.model_dump(exclude={"price_rupees", "pickup_start", "pickup_end"}),
            "pickup_start": self.pickup_start.replace(tzinfo=KOLKATA),
            "pickup_end": self.pickup_end.replace(tzinfo=KOLKATA),
            "remaining_kg": self.total_kg,
            "price_paise": int(self.price_rupees * 100),
        }


def buyer_listings(crop: str = "", locality: str = "", pickup_date: date | None = None):
    query = select(
        Listing.id, Listing.crop, Listing.locality, Listing.notes,
        Listing.pickup_start, Listing.pickup_end, Listing.remaining_kg, Listing.price_paise,
    ).where(Listing.status == "published", Listing.pickup_end > datetime.now(UTC))
    if crop.strip():
        query = query.where(func.lower(Listing.crop) == func.lower(crop.strip()))
    if locality.strip():
        query = query.where(func.lower(Listing.locality) == func.lower(locality.strip()))
    if pickup_date:
        day_start = datetime.combine(pickup_date, time.min, KOLKATA)
        day_end = day_start + timedelta(days=1)
        query = query.where(Listing.pickup_start < day_end, Listing.pickup_end > day_start)
    return query
