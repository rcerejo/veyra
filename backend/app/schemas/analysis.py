"""Metric definitions, and the plan of one analytical question.

A definition ("contract") says once what a business word means. A plan refers to definitions by
id and holds everything else the answer depends on: groups, filters, periods and comparisons.
Neither holds SQL. SQL is compiled from them, and a follow-up question edits the plan.
"""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Name = Field(min_length=1, max_length=128)
Place = Annotated[str, Field(pattern=r'^[^.]{1,128}\.[^.]{1,128}$')]  # table.column
Scalar = str | int | float | None
Grain = Literal['day', 'week', 'month', 'quarter', 'year', 'weekday']


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Condition(Strict):
    """Keep only, or all except, the rows that hold one of these stored values. None is an empty cell."""
    table: str = Name
    column: str = Name
    keep: Literal['only', 'except'] = 'only'
    values: list[Scalar] = Field(min_length=1, max_length=50)


class Metric(Strict):
    id: str = Field(min_length=1, max_length=300)
    name: str = Field(min_length=2, max_length=120)
    also_called: list[str] = Field(default_factory=list, max_length=20)
    description: str = Field(default='', max_length=500)
    kind: Literal['count', 'sum', 'average', 'median', 'max', 'min', 'count_distinct', 'ratio', 'difference', 'repeat', 'returning', 'first', 'elapsed']
    table: str | None = None
    column: str | None = None
    # The date a period applies to: a column of the table, or table.column of one it belongs to.
    date: str | None = None
    only: list[Condition] = Field(default_factory=list, max_length=10)
    # Two other metrics: of / by for a ratio, of - minus for a difference.
    of: str | None = None
    by: str | None = None
    minus: str | None = None
    by_all_dates: bool = False
    # returning: people counted from "first" (their first row) or from a table.column date.
    start: str | None = None
    days: int | None = Field(default=None, ge=1, le=3650)
    default_days: int | None = Field(default=None, ge=1, le=3650)
    # elapsed: whole days from the date to the column, for every row or only the first row of each thing the date is of.
    first: bool = False
    # Which of those rows ends the wait. With both dates on one table, it starts from the first row, or for "next" from the row before,
    # and start names the table of the people or things whose rows they are.
    pick: Literal['first', 'second', 'third', 'last', 'next'] = 'first'
    # Rows from before the starting date do not count, so "within 30 days of signing up" cannot mean a year earlier.
    since: bool = False
    summary: Literal['average', 'median', 'max', 'min'] = 'average'
    # The same measure one level down, used only when the question splits it further.
    detail: str | None = None
    unit: Literal['currency', 'number', 'percent', 'date'] = 'number'
    lower_is_better: bool | None = None

    @model_validator(mode='after')
    def complete(self):
        needs = {'ratio': ('of', 'by'), 'difference': ('of', 'minus'), 'count': ('table',), 'returning': ('table', 'column', 'date', 'start', 'days'),
            'repeat': ('table', 'column', 'date'), 'first': ('table', 'column', 'date'), 'elapsed': ('table', 'column', 'date')}.get(self.kind, ('table', 'column'))
        missing = [n for n in needs if getattr(self, n) is None]
        if missing:
            raise ValueError(f'{self.name} is a {self.kind} and needs {", ".join(missing)}')
        return self


class Dimension(Strict):
    """One name for a way to split numbers, and every column that holds it."""
    name: str = Field(min_length=2, max_length=60)
    also_called: list[str] = Field(default_factory=list, max_length=20)
    columns: list[Place] = Field(min_length=1, max_length=10)


class Segment(Strict):
    """A named set of values of one dimension."""
    name: str = Field(min_length=2, max_length=60)
    also_called: list[str] = Field(default_factory=list, max_length=20)
    dimension: str = Field(min_length=2, max_length=60)
    values: list[str] = Field(min_length=1, max_length=50)


class Window(Strict):
    """A period in whole days. The end is not included."""
    start: str | None = Field(default=None, pattern=r'^\d{4}-\d{2}-\d{2}$')
    end: str | None = Field(default=None, pattern=r'^\d{4}-\d{2}-\d{2}$')
    label: str = Field(default='', max_length=120)
    # What "the period before" means: this many units back.
    unit: Literal['day', 'month'] = 'day'
    size: int = Field(default=0, ge=0, le=40000)


class Split(Strict):
    name: str = Name
    columns: list[Place] = Field(min_length=1, max_length=20)


class Filter(Strict):
    name: str = Name
    columns: list[Place] = Field(min_length=1, max_length=20)
    operator: Literal['in', 'not_in', 'gt', 'gte', 'lt', 'lte', 'between'] = 'in'
    values: list[Scalar] = Field(min_length=1, max_length=50)
    # For a share: this filter describes the part, not the whole.
    part: bool = False


class Related(Strict):
    """Keep only things (such as customers) with, or without, rows in another table."""
    entity: str = Name
    table: str = Name
    metric: str | None = None  # Counts only the rows that this definition counts.
    negated: bool = False
    operator: Literal['gt', 'gte', 'lt', 'lte', 'eq'] | None = None
    count: int | None = Field(default=None, ge=0)
    filters: list[Filter] = Field(default_factory=list, max_length=10)
    window: Window | None = None
    label: str = Field(default='', max_length=200)
    part: bool = False


class Rank(Strict):
    by: Literal['value', 'change', 'percent'] = 'value'
    descending: bool = True
    limit: int | None = Field(default=None, ge=1, le=1000)
    within: str | None = None  # Rank inside each group of this split.


class Threshold(Strict):
    on: Literal['value', 'change'] = 'value'
    operator: Literal['gt', 'gte', 'lt', 'lte']
    value: float


class Analysis(Strict):
    version: Literal[1] = 1
    metrics: list[str] = Field(min_length=1, max_length=4)
    # Measures made for this question alone, such as a plain count of rows.
    local: list[Metric] = Field(default_factory=list, max_length=8)
    splits: list[Split] = Field(default_factory=list, max_length=3)
    grain: Grain | None = None
    filters: list[Filter] = Field(default_factory=list, max_length=20)
    related: list[Related] = Field(default_factory=list, max_length=5)
    window: Window | None = None
    compare: Window | None = None
    compare_as: Literal['previous', 'year', 'fixed'] | None = None
    # The comparison period holds this many periods, and their average is compared.
    compare_average: int | None = Field(default=None, ge=1, le=120)
    # share: part of the whole. running: total so far. growth: change from the period before.
    show: Literal['value', 'share', 'running', 'growth', 'mean', 'groups', 'top_share', 'group_share'] = 'value'
    percent_first: bool = False
    rank: Rank | None = None
    threshold: Threshold | None = None


class Conversation(Strict):
    """What a follow-up question continues from. The client holds it; it is checked on every use."""
    database: str = Field(max_length=255)
    fingerprint: str = Field(pattern=r'^[0-9a-f]{64}$')
    analysis: Analysis


class Definition(BaseModel):
    id: str
    name: str
    description: str
