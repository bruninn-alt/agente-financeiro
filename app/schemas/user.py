import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, field_validator


class UserCreate(BaseModel):
    whatsapp_number: str
    display_name: str | None = None

    @field_validator("whatsapp_number")
    @classmethod
    def _normalize_number(cls, value: str) -> str:
        digits = re.sub(r"\D", "", value)
        if not 10 <= len(digits) <= 15:
            raise ValueError("Informe o número com DDI e DDD, por exemplo 5511999998888.")
        return digits

    @field_validator("display_name")
    @classmethod
    def _clean_name(cls, value: str | None) -> str | None:
        return value.strip()[:120] or None if value else None


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    whatsapp_number: str
    display_name: str | None
    created_at: datetime


class UserCreated(BaseModel):
    created: bool
    user: UserOut
