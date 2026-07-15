# Natural Language Expense Tracker

Type or speak your daily expenses in plain language (e.g. *"spent 450 on lunch with
friends today"*), and this app parses them into structured data, validates them through
backend guardrails, remembers recent context so you can say things like *"same as before
but for dinner,"* and visualizes your spending.

```
 Voice input --> Whisper API --> transcribed text ---\
                                                        >--> Guardrails --> LLM parser (structured output)
 Text input  -------------------------------------------/                        |
                                                                                   v
                                                                    Memory (last 1 hour, DB-backed)
                                                                                   |
                                                                                   v
                                                                          SQLite database
                                                                                   |
                                                                                   v
                                                                    FastAPI  -->  Streamlit UI
```

## Architecture

This is a two-service app: a **FastAPI backend** that owns the database, the OpenAI/Whisper
calls, and all guardrails; and a **Streamlit frontend** that only talks to the backend over
HTTP and never touches the database or API keys directly. That split matters — the frontend
is safe to eventually expose to real users without ever leaking your OpenAI key.

## Tech stack

- **FastAPI** — backend API
- **OpenAI** (`gpt-4o-mini` with structured outputs, `whisper-1` for transcription)
- **Pydantic** — request/response validation and the core guardrail schema
- **SQLite** — expense + conversation-log storage
- **Streamlit** — frontend UI
- **matplotlib / pandas** — charts

## Guardrails

**Backend:**
- Pydantic schema enforces amount bounds, a fixed category enum (the LLM can't invent new
  categories), and a description length limit
- A custom validator rejects suspicious content (SQL-injection-style and prompt-injection
  patterns) in free-text fields
- All database writes use parameterized queries — never string-formatted SQL
- Every OpenAI/Whisper call is wrapped in try/except and returns a proper HTTP error
  instead of crashing

**Frontend:**
- Client-side input length limit
- Always shows the parsed expense back to the user before it's treated as final
- Graceful error messages if the backend is unreachable or times out, instead of a blank
  screen

## Memory

Uses **long-term, database-backed memory** rather than an in-memory Python list — so
context survives server restarts. Only expenses from the **last 1 hour** are pulled into
the LLM prompt as context (configurable via `ConversationMemory(hours=...)` in
`backend/main.py`), which keeps prompts small and cheap regardless of how much history
accumulates in the database over time. Nothing is ever deleted from the database itself —
the 1-hour window only limits what's fed to the LLM for context resolution, not what's kept
for your actual records/charts.

## Setup

### 1. Backend

```bash
cd backend
pip install -r requirements.txt
cp .env.example key.env   # then add your real OPENAI_API_KEY
uvicorn main:app --reload
```

Visit `http://127.0.0.1:8000/docs` for interactive API docs — test endpoints here before
touching the frontend, to isolate backend issues from frontend issues.

### 2. Frontend (separate terminal)

```bash
cd frontend
pip install -r requirements.txt
streamlit run app.py
```

Visit `http://localhost:8501`.

## API Endpoints

| Endpoint | Method | Purpose |
|---|---|---|
| `/health` | GET | Liveness check |
| `/expenses/text` | POST | Parse + save an expense from typed text |
| `/expenses/voice` | POST | Transcribe (Whisper) + parse + save from an uploaded audio file |
| `/expenses` | GET | List recent raw expense rows |
| `/expenses/summary` | GET | Pre-aggregated category/day/month totals, for charts |

## Usage

Open the Streamlit app and either:
- Type an expense and click **Parse & Save**
- Upload a short voice recording and click **Transcribe & Save**

Then check the **History** and **Charts** tabs to see everything logged so far.

## Troubleshooting

- **Seeing an unexpected JSON response on the expected port** — you likely have a leftover
  server from a different project still running on that port. On Windows, find it with
  `netstat -ano | findstr :<port>` and stop it with `taskkill /PID <pid> /F`. Check for
  duplicate `uvicorn`/`streamlit` processes with
  `wmic process where "name='python.exe'" get ProcessId,CommandLine`.
- **"Invalid HTTP request received"** in the server terminal — usually the browser trying
  `https://` against a plain `http://` local server. Type the URL explicitly with `http://`.
- **`no such column` errors from SQLite** — you likely have an old `expenses.db` file from
  a different schema. Delete it (or `DROP TABLE expenses`) and let `init_db()` in
  `backend/main.py` recreate it fresh.

## Next steps

- Add user accounts (a `user_id` column) for multi-user support
- Deploy the backend to AWS (EC2 or Lambda) and the frontend separately, or containerize
  both together
- Store raw voice recordings in S3 if you want to keep them instead of discarding after
  transcription
- Swap SQLite for Postgres/RDS if this grows beyond personal use
