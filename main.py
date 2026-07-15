"""
FastAPI backend for the Natural Language Expense Tracker.

This wraps the exact same functions from your notebook (init_db, ConversationMemory,
parse_expense_text, save_expense, transcribe_audio) into real HTTP endpoints that a
frontend (Streamlit, React, mobile app, anything) can call.

Run with:
    uvicorn main:app --reload
Then open http://127.0.0.1:8000/docs for interactive API docs (FastAPI generates this
automatically - it's the fastest way to test each endpoint without a frontend yet).
"""
import os
import re
import sqlite3
from datetime import datetime, timedelta
from enum import Enum
from typing import Optional, List

from fastapi import FastAPI, UploadFile, File, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator
from dotenv import load_dotenv
from openai import OpenAI

# ============ Config ============
ENV_PATH = "key.env"
DB_PATH = "expenses.db"
MODEL = "gpt-4o-mini"
WHISPER_MODEL = "whisper-1"

load_dotenv(ENV_PATH)
api_key = os.getenv("OPENAI_API_KEY")
if not api_key:
    raise ValueError(f"No OPENAI_API_KEY found in {ENV_PATH}")

client = OpenAI(api_key=api_key)

app = FastAPI(title="Expense Tracker API")

# Allow your frontend (running on a different port) to call this API.
# Tighten allow_origins to your actual frontend URL before deploying for real.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ============ Schema / Guardrails (Step 2 from your notebook) ============

class ExpenseCategory(str, Enum):
    FOOD = "Food"
    TRANSPORT = "Transport"
    SHOPPING = "Shopping"
    BILLS = "Bills"
    ENTERTAINMENT = "Entertainment"
    HEALTH = "Health"
    GROCERIES = "Groceries"
    OTHER = "Other"

MAX_REASONABLE_AMOUNT = 1_000_000

class ExpenseEntry(BaseModel):
    amount: float = Field(..., gt=0, le=MAX_REASONABLE_AMOUNT)
    category: ExpenseCategory
    description: str = Field(..., min_length=1, max_length=200)
    date: str

    @field_validator("description")
    @classmethod
    def no_suspicious_content(cls, v):
        suspicious_patterns = [r"drop\s+table", r";--", r"<script", r"ignore previous instructions"]
        for pat in suspicious_patterns:
            if re.search(pat, v, re.IGNORECASE):
                raise ValueError("Suspicious content detected in description")
        return v


# ============ Request/response models for the API itself ============

class TextExpenseRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=500)


class ExpenseResponse(BaseModel):
    saved: bool
    id: Optional[int] = None
    entry: Optional[ExpenseEntry] = None
    transcribed_text: Optional[str] = None


# ============ Database (Step 1) ============

def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS expenses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        amount REAL NOT NULL,
        category TEXT NOT NULL,
        description TEXT,
        date TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS conversation_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        message TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """)
    conn.commit()
    conn.close()

init_db()


# ============ Memory (Step 3) ============

class ConversationMemory:
    def __init__(self, db_path: str = DB_PATH, hours: int = 1):
        self.db_path = db_path
        self.hours = hours

    def add_turn(self, user_message: str):
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO conversation_log (message, created_at) VALUES (?, ?)",
            (user_message, datetime.now().isoformat())
        )
        conn.commit()
        conn.close()

    def _get_recent_expenses(self) -> List[dict]:
        cutoff_time = (datetime.now() - timedelta(hours=self.hours)).isoformat()
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()
        cur.execute(
            "SELECT amount, category, description, date FROM expenses WHERE created_at >= ? ORDER BY created_at DESC",
            (cutoff_time,)
        )
        rows = cur.fetchall()
        conn.close()
        return [{"amount": r[0], "category": r[1], "description": r[2], "date": r[3]} for r in rows]

    def context_string(self) -> str:
        recent = self._get_recent_expenses()
        if not recent:
            return f"No prior expenses in the last {self.hours} hour(s)."
        lines = [f"- {e['amount']} for {e['description']} ({e['category']}) on {e['date']}"
                  for e in recent]
        return f"Expenses from the last {self.hours} hour(s):\n" + "\n".join(lines)


memory = ConversationMemory()


# ============ LLM parsing (Step 4) ============

def parse_expense_text(user_text: str) -> ExpenseEntry:
    today = datetime.now().strftime("%Y-%m-%d")

    system_prompt = f"""You are an expense-parsing assistant. Extract a single expense
from the user's message into the required structured format.

Rules:
- If no date is mentioned, use today's date: {today}
- Map the expense to the closest matching category from the allowed list only
- If the message references a previous expense (e.g. "same as before", "like yesterday's lunch"),
  use the session context below to resolve it
- If amount or description is genuinely missing/unclear, make a reasonable best guess
  rather than leaving it blank

{memory.context_string()}
"""

    completion = client.beta.chat.completions.parse(
        model=MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ],
        response_format=ExpenseEntry,
        temperature=0,
    )
    return completion.choices[0].message.parsed


# ============ Save (Step 5) ============

def save_expense(entry: ExpenseEntry) -> int:
    if entry.amount <= 0 or entry.amount > MAX_REASONABLE_AMOUNT:
        raise ValueError("Amount failed guardrail check at save time")

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO expenses (amount, category, description, date, created_at) VALUES (?, ?, ?, ?, ?)",
        (entry.amount, entry.category.value, entry.description, entry.date, datetime.now().isoformat())
    )
    conn.commit()
    new_id = cur.lastrowid
    conn.close()
    return new_id


# ============ Voice transcription (Step 6) ============

def transcribe_audio_bytes(file_bytes: bytes, filename: str) -> str:
    # Whisper needs a file-like object with a name; write to a temp file first.
    temp_path = f"_temp_{filename}"
    with open(temp_path, "wb") as f:
        f.write(file_bytes)
    try:
        with open(temp_path, "rb") as f:
            transcript = client.audio.transcriptions.create(model=WHISPER_MODEL, file=f)
    finally:
        os.remove(temp_path)
    return transcript.text


# ============ Endpoints ============

@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/expenses/text", response_model=ExpenseResponse)
def add_expense_from_text(payload: TextExpenseRequest):
    """Frontend calls this for typed input. No auto-confirm here - the frontend
    is expected to show the parsed result to the user and call /expenses/confirm
    separately, OR pass confirm=true if you want a one-step flow (see below)."""
    try:
        entry = parse_expense_text(payload.text)
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"Could not parse expense: {e}")

    expense_id = save_expense(entry)
    memory.add_turn(payload.text)
    return ExpenseResponse(saved=True, id=expense_id, entry=entry)


@app.post("/expenses/voice", response_model=ExpenseResponse)
async def add_expense_from_voice(audio: UploadFile = File(...)):
    """Frontend calls this with an uploaded audio file (mic recording or file upload)."""
    file_bytes = await audio.read()
    if len(file_bytes) == 0:
        raise HTTPException(status_code=400, detail="Empty audio file")

    try:
        transcribed_text = transcribe_audio_bytes(file_bytes, audio.filename)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Transcription failed: {e}")

    try:
        entry = parse_expense_text(transcribed_text)
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"Could not parse expense: {e}")

    expense_id = save_expense(entry)
    memory.add_turn(transcribed_text)
    return ExpenseResponse(saved=True, id=expense_id, entry=entry, transcribed_text=transcribed_text)


@app.get("/expenses")
def list_expenses(limit: int = Query(default=100, le=1000)):
    """Returns raw expense rows - used by the frontend to build tables/charts."""
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        "SELECT id, amount, category, description, date, created_at FROM expenses ORDER BY created_at DESC LIMIT ?",
        (limit,)
    )
    rows = cur.fetchall()
    conn.close()
    return [
        {"id": r[0], "amount": r[1], "category": r[2], "description": r[3], "date": r[4], "created_at": r[5]}
        for r in rows
    ]


@app.get("/expenses/summary")
def expense_summary():
    """Pre-aggregated data for charts, so the frontend doesn't need to do the math itself."""
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.execute("SELECT category, SUM(amount) FROM expenses GROUP BY category ORDER BY SUM(amount) DESC")
    by_category = [{"category": r[0], "total": r[1]} for r in cur.fetchall()]

    cur.execute("SELECT date, SUM(amount) FROM expenses GROUP BY date ORDER BY date ASC")
    by_day = [{"date": r[0], "total": r[1]} for r in cur.fetchall()]

    cur.execute("SELECT strftime('%Y-%m', date) as month, SUM(amount) FROM expenses GROUP BY month ORDER BY month ASC")
    by_month = [{"month": r[0], "total": r[1]} for r in cur.fetchall()]

    conn.close()
    return {"by_category": by_category, "by_day": by_day, "by_month": by_month}
