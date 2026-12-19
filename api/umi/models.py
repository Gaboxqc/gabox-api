"""Tables and schemas for Umi's landing page.

Timestamps are naive UTC, like the rest of the API (see `api.core.auth.models`).
"""

from datetime import datetime
from typing import Literal

from pydantic import EmailStr
from sqlmodel import Field, SQLModel

from api.core.auth.models import utcnow

UmiLang = Literal["en", "es"]


class UmiWaitlistSignupBase(SQLModel):
    # 254 is the longest address SMTP allows.
    email: str = Field(max_length=254)
    # The page's language when they joined, so the one email they get can be in it.
    lang: str = Field(default="en", max_length=2)


class UmiWaitlistSignup(UmiWaitlistSignupBase, table=True):
    __tablename__: str = "umi_waitlist_signup"

    id: int | None = Field(default=None, primary_key=True)
    # Stored lowercased, so the same person typing their address twice is one row.
    email: str = Field(max_length=254, unique=True, index=True)
    created_at: datetime = Field(default_factory=utcnow, index=True)
    updated_at: datetime = Field(default_factory=utcnow)


class UmiWaitlistCreate(SQLModel):
    email: EmailStr = Field(max_length=254)
    lang: UmiLang = "en"
    # Honeypot: hidden from people on the page, so only a bot fills it in.
    website: str | None = Field(default=None, max_length=200)


class UmiWaitlistRead(UmiWaitlistSignupBase):
    id: int
    created_at: datetime
    updated_at: datetime
