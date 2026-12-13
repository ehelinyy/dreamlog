from datetime import date, datetime

from pydantic import BaseModel, Field


class DreamIn(BaseModel):
    dream_date: date = Field(default_factory=date.today)
    title: str = Field(default="", max_length=120)
    content: str = Field(min_length=1, max_length=10000)
    clarity: int = Field(ge=1, le=5)
    positivity: int = Field(ge=1, le=5)
    lucid: bool = False
    tags: list[str] = Field(default_factory=list, max_length=12)


class Dream(DreamIn):
    id: int
    created_at: datetime
    image_data: str | None = None


class DreamImageIn(BaseModel):
    image_data: str = Field(min_length=20)


class ExpenseIn(BaseModel):
    description: str = Field(min_length=1, max_length=200)
    amount: float = Field(gt=0, description="Amount in TRY.")
    category: str = "other"


class Expense(ExpenseIn):
    id: int


class ExpenseTotal(BaseModel):
    count: int
    total: float
