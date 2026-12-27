from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ContextTerm(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    phrase: str = Field(min_length=2, max_length=60, pattern=r"^\w[\w '&/-]*$")
    table: str = Field(min_length=1, max_length=128)
    column: str | None = Field(default=None, min_length=1, max_length=128)
    value: str | None = Field(default=None, min_length=1, max_length=80)

    @model_validator(mode='after')
    def value_needs_column(self):
        if self.value is not None and self.column is None:
            raise ValueError('A value needs the column it is stored in')
        return self


class ContextUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    database: str = Field(min_length=1, max_length=255)
    fingerprint: str = Field(pattern=r'^[0-9a-f]{64}$')
    version: int = Field(ge=0)
    terms: list[ContextTerm] = Field(max_length=200)


class DatasetContext(BaseModel):
    database: str
    fingerprint: str
    version: int = 0
    # True when the schema changed after these terms were saved; they are not applied.
    stale: bool = False
    terms: list[ContextTerm] = Field(default_factory=list)


class Interpretation(BaseModel):
    phrase: str
    meaning: str
    source: Literal['workspace', 'built_in']
