from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.analysis import Dimension, Metric, Segment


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


class ContextNote(BaseModel):
    """What a table or column means, in plain language. Never executed or used as a definition."""
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    table: str = Field(min_length=1, max_length=128)
    column: str | None = Field(default=None, min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=500)


class ReviewItem(BaseModel):
    table: str
    column: str
    reason: str


class DateDefault(BaseModel):
    model_config = ConfigDict(extra='forbid')
    table: str = Field(min_length=1, max_length=128)
    column: str = Field(min_length=1, max_length=128)


class RowFilter(BaseModel):
    """Keep only, or leave out, rows holding these stored values. None is an empty cell."""
    model_config = ConfigDict(extra='forbid')
    column: str = Field(min_length=1, max_length=128)
    keep: Literal['only', 'except']
    values: list[str | None] = Field(min_length=1, max_length=50)


class TableMapping(BaseModel):
    """Which stored table and columns a dashboard table such as users is read from."""
    model_config = ConfigDict(extra='forbid')
    role: str = Field(min_length=1, max_length=40)
    table: str = Field(min_length=1, max_length=128)
    columns: dict[str, str] = Field(max_length=20)
    filters: list[RowFilter] = Field(default_factory=list, max_length=5)
    # How each date is stored. Worked out from the data on save; a client's value is ignored.
    formats: dict[str, Literal['iso', 'unix', 'unix_ms']] = Field(default_factory=dict)


class DateChoice(BaseModel):
    table: str
    columns: list[str]


class ContextUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    database: str = Field(min_length=1, max_length=255)
    fingerprint: str = Field(pattern=r'^[0-9a-f]{64}$')
    version: int = Field(ge=0)
    terms: list[ContextTerm] = Field(max_length=200)
    notes: list[ContextNote] = Field(default_factory=list, max_length=5000)
    dates: list[DateDefault] = Field(default_factory=list, max_length=1000)
    mappings: list[TableMapping] = Field(default_factory=list, max_length=20)
    metrics: list[Metric] = Field(default_factory=list, max_length=200)
    dimensions: list[Dimension] = Field(default_factory=list, max_length=100)
    segments: list[Segment] = Field(default_factory=list, max_length=100)


class DatasetContext(BaseModel):
    database: str
    fingerprint: str
    version: int = 0
    # True when the schema changed after these terms were saved; they are not applied.
    stale: bool = False
    terms: list[ContextTerm] = Field(default_factory=list)
    notes: list[ContextNote] = Field(default_factory=list)
    dates: list[DateDefault] = Field(default_factory=list)
    mappings: list[TableMapping] = Field(default_factory=list)
    # What the business words mean. The only place a metric is defined.
    metrics: list[Metric] = Field(default_factory=list)
    dimensions: list[Dimension] = Field(default_factory=list)
    segments: list[Segment] = Field(default_factory=list)
    # Computed on read, never stored: comments written in the database's own definition,
    # and undocumented columns whose names do not explain themselves.
    database_notes: list[ContextNote] = Field(default_factory=list)
    review: list[ReviewItem] = Field(default_factory=list)
    # Tables where a date question needs a choice, with the columns that hold dates.
    date_choices: list[DateChoice] = Field(default_factory=list)
    # Tables the dashboards read, whether each was found, and an unapplied guess.
    roles: list[dict] = Field(default_factory=list)


class Interpretation(BaseModel):
    phrase: str
    meaning: str
    source: Literal['workspace', 'built_in', 'model']
