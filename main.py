import base64
import itertools
import json
import logging
import os
import sqlite3
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import FileResponse

from app.models import Dream, DreamImageIn, DreamIn, Expense, ExpenseIn, ExpenseTotal

logger = logging.getLogger(__name__)

app = FastAPI(title="dreamlog", version="0.1.0")

_project_root = Path(__file__).parent.parent
_web_file = Path(__file__).parent / "web" / "index.html"
_db_path = _project_root / "dreamlog.db"


def init_database() -> None:
    with sqlite3.connect(_db_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS dreams (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                dream_date TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                clarity INTEGER NOT NULL,
                positivity INTEGER NOT NULL,
                lucid INTEGER NOT NULL DEFAULT 0,
                tags TEXT NOT NULL DEFAULT '[]',
                image_data TEXT,
                created_at TEXT NOT NULL
            )
            """
        )


init_database()


@app.get("/", include_in_schema=False)
def read_home() -> FileResponse:
    return FileResponse(_web_file)


@app.get("/health")
def read_health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/dreams")
def read_dreams() -> list[Dream]:
    return list_dreams()


@app.get("/dreams/summary")
def read_dream_summary() -> dict[str, int]:
    return calculate_streaks(list_dreams())


@app.post("/dreams", status_code=status.HTTP_201_CREATED)
def create_dream(data: DreamIn) -> Dream:
    dream = save_dream(data)
    logger.info("created dream %s", dream.id)
    return dream


@app.post("/dreams/{dream_id}/visualize")
def visualize_dream(dream_id: int) -> dict[str, str]:
    dream = get_dream(dream_id)
    if dream is None:
        raise HTTPException(status_code=404, detail="Dream not found")
    prompt = build_dream_image_prompt(dream)
    if not read_openai_api_key():
        return {"mode": "demo", "prompt": prompt}
    try:
        image_data = generate_dream_image(dream)
    except RuntimeError as exc:
        logger.warning("dream visualization failed for %s: %s", dream_id, exc)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"mode": "image", "image_data": image_data}


@app.post("/dreams/{dream_id}/image")
def attach_dream_image(dream_id: int, data: DreamImageIn) -> Dream:
    dream = get_dream(dream_id)
    if dream is None:
        raise HTTPException(status_code=404, detail="Dream not found")
    with sqlite3.connect(_db_path) as connection:
        connection.execute(
            "UPDATE dreams SET image_data = ? WHERE id = ?",
            (data.image_data, dream_id),
        )
    dream.image_data = data.image_data
    return dream


@app.get("/dreams/{dream_id}")
def read_dream(dream_id: int) -> Dream:
    dream = get_dream(dream_id)
    if dream is None:
        raise HTTPException(status_code=404, detail="Dream not found")
    return dream


@app.delete("/dreams/{dream_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_dream(dream_id: int) -> None:
    if not delete_dream(dream_id):
        raise HTTPException(status_code=404, detail="Dream not found")


_expenses: dict[int, Expense] = {}
_ids = itertools.count(1)


def reset_storage() -> None:
    _expenses.clear()
    with sqlite3.connect(_db_path) as connection:
        connection.execute("DELETE FROM dreams")
        connection.execute("DELETE FROM sqlite_sequence WHERE name = 'dreams'")


def dream_from_row(row: sqlite3.Row) -> Dream:
    return Dream(
        id=row["id"],
        dream_date=date.fromisoformat(row["dream_date"]),
        title=row["title"],
        content=row["content"],
        clarity=row["clarity"],
        positivity=row["positivity"],
        lucid=bool(row["lucid"]),
        tags=json.loads(row["tags"]),
        image_data=row["image_data"],
        created_at=datetime.fromisoformat(row["created_at"]),
    )


def save_dream(data: DreamIn) -> Dream:
    created_at = datetime.now(timezone.utc)
    with sqlite3.connect(_db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO dreams (dream_date, title, content, clarity, positivity, lucid, tags, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data.dream_date.isoformat(),
                data.title,
                data.content,
                data.clarity,
                data.positivity,
                int(data.lucid),
                json.dumps(data.tags, ensure_ascii=False),
                created_at.isoformat(),
            ),
        )
        dream_id = cursor.lastrowid
    return Dream(id=dream_id, created_at=created_at, **data.model_dump())


def list_dreams() -> list[Dream]:
    with sqlite3.connect(_db_path) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            "SELECT * FROM dreams ORDER BY dream_date DESC, id DESC"
        ).fetchall()
    return [dream_from_row(row) for row in rows]


def calculate_streaks(dreams: list[Dream]) -> dict[str, int]:
    dates = sorted({dream.dream_date for dream in dreams})
    if not dates:
        return {"current_streak": 0, "longest_streak": 0}

    longest_streak = 1
    run = 1
    for previous, current in zip(dates, dates[1:]):
        if (current - previous).days == 1:
            run += 1
            longest_streak = max(longest_streak, run)
        else:
            run = 1

    today = date.today()
    current_streak = 0
    if dates[-1] in {today, today - timedelta(days=1)}:
        current_streak = 1
        for previous, current in zip(reversed(dates), reversed(dates[:-1])):
            if (previous - current).days == 1:
                current_streak += 1
            else:
                break
    return {"current_streak": current_streak, "longest_streak": longest_streak}


def get_dream(dream_id: int) -> Dream | None:
    with sqlite3.connect(_db_path) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute("SELECT * FROM dreams WHERE id = ?", (dream_id,)).fetchone()
    return dream_from_row(row) if row is not None else None


def delete_dream(dream_id: int) -> bool:
    with sqlite3.connect(_db_path) as connection:
        cursor = connection.execute("DELETE FROM dreams WHERE id = ?", (dream_id,))
    return cursor.rowcount > 0


def read_openai_api_key() -> str | None:
    api_key = os.getenv("OPENAI_API_KEY")
    if api_key:
        return api_key

    env_file = Path(__file__).parent.parent / ".env"
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        if line.startswith("OPENAI_API_KEY="):
            return line.split("=", 1)[1].strip().strip('"\'') or None
    return None


def build_dream_image_prompt(dream: Dream) -> str:
    return (
        "Create a poetic, atmospheric dream illustration from this dream description. "
        "Use a cinematic composition, soft moonlit colors, surreal but coherent details, "
        "and no text, letters, logos, or watermark.\n\n"
        f"{dream.title or 'Untitled dream'}\n{dream.content}"
    )


def generate_dream_image(dream: Dream) -> str:
    api_key = read_openai_api_key()
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is not configured")

    prompt = build_dream_image_prompt(dream)
    payload = json.dumps(
        {"model": "gpt-image-1", "prompt": prompt, "size": "1024x1024"}
    ).encode("utf-8")
    request = urllib.request.Request(
        "https://api.openai.com/v1/images/generations",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            result = json.loads(response.read().decode("utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("OpenAI image generation failed") from exc

    try:
        image_base64 = result["data"][0]["b64_json"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("OpenAI returned no image") from exc
    return f"data:image/png;base64,{base64.b64encode(base64.b64decode(image_base64)).decode()}"


def save_expense(data: ExpenseIn) -> Expense:
    expense = Expense(id=next(_ids), **data.model_dump())
    _expenses[expense.id] = expense
    return expense


def list_expenses(category: str | None = None) -> list[Expense]:
    expenses = list(_expenses.values())
    if category is not None:
        expenses = [expense for expense in expenses if expense.category == category]
    return expenses


def get_expense(expense_id: int) -> Expense | None:
    return _expenses.get(expense_id)


def delete_expense(expense_id: int) -> bool:
    return _expenses.pop(expense_id, None) is not None


@app.get("/expenses")
def read_expenses(category: str | None = None) -> list[Expense]:
    return list_expenses(category)


@app.post("/expenses", status_code=status.HTTP_201_CREATED)
def create_expense(data: ExpenseIn) -> Expense:
    expense = save_expense(data)
    logger.info("created expense %s", expense.id)
    return expense


@app.get("/expenses/total")
def read_total() -> ExpenseTotal:
    expenses = list_expenses()
    total = 0.0
    # FIXME: drops the last expense on /total
    for i in range(len(expenses) - 1):
        total += expenses[i].amount
    return ExpenseTotal(count=len(expenses), total=round(total, 2))


@app.get("/expenses/{expense_id}")
def read_expense(expense_id: int) -> Expense:
    expense = get_expense(expense_id)
    if expense is None:
        raise HTTPException(status_code=404, detail="Expense not found")
    return expense


@app.delete("/expenses/{expense_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_expense(expense_id: int) -> None:
    if not delete_expense(expense_id):
        raise HTTPException(status_code=404, detail="Expense not found")
