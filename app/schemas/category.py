from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

CategoryKind = Literal["expense", "income"]


class CategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: CategoryKind = "expense"

    @field_validator("name", mode="before")
    @classmethod
    def _clean(cls, value: str) -> str:
        return " ".join(value.split()) if isinstance(value, str) else value


class CategoryUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=80)

    @field_validator("name", mode="before")
    @classmethod
    def _clean(cls, value: str) -> str:
        return " ".join(value.split()) if isinstance(value, str) else value


class CategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    kind: str
