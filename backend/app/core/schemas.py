import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class Schema(BaseModel):
    model_config = ConfigDict(from_attributes=True, str_strip_whitespace=True)


class Out(Schema):
    id: uuid.UUID


class Stamped(Out):
    created_at: datetime
    updated_at: datetime


Name = Annotated[str, StringConstraints(min_length=1, max_length=200, strip_whitespace=True)]
ShortName = Annotated[str, StringConstraints(min_length=1, max_length=80, strip_whitespace=True)]
Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$")]
Cents = Annotated[int, Field(ge=0, le=100_000_000)]
SignedCents = Annotated[int, Field(ge=-100_000_000, le=100_000_000)]
Pin = Annotated[str, StringConstraints(pattern=r"^\d{4,8}$")]


class Page[T](BaseModel):
    items: list[T]
    total: int
