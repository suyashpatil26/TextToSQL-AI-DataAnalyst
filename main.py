import traceback
import os
import re
import sqlite3
from io import BytesIO
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from langchain_google_genai import ChatGoogleGenerativeAI


# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATABASE_DIR = BASE_DIR / "database"
DB_PATH = DATABASE_DIR / "analyst.db"

DATA_DIR.mkdir(exist_ok=True)
DATABASE_DIR.mkdir(exist_ok=True)

load_dotenv(BASE_DIR / ".env")

GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")

app = FastAPI(
    title="Text-to-SQL AI Data Analyst",
    description="Ask questions about your CSV data using natural language.",
    version="1.0.0"
)

app.mount(
    "/static",
    StaticFiles(directory=str(BASE_DIR / "static")),
    name="static"
)

templates = Jinja2Templates(
    directory=str(BASE_DIR / "templates")
)


# --------------------------------------------------
# GEMINI MODEL + SQL GENERATION
# --------------------------------------------------

# Tried in order. If one is busy (503), the next one is used.
MODEL_FALLBACKS = [
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash",
]


def get_gemini_model(model_name: str):
    if not GOOGLE_API_KEY:
        raise HTTPException(
            status_code=500,
            detail="Gemini API key is missing. Check your .env file."
        )

    return ChatGoogleGenerativeAI(
        model=model_name,
        temperature=0,
        google_api_key=GOOGLE_API_KEY,
        timeout=20,
        max_retries=0,
    )


def quick_sql(question: str):
    """Answer simple questions instantly, without calling Gemini."""
    q = question.lower().strip().rstrip("?.! ")

    if any(k in q for k in [
        "how many records", "how many rows",
        "count records", "count rows",
        "number of records", "number of rows",
        "total records", "total rows",
    ]):
        return "SELECT COUNT(*) AS total_records FROM uploaded_data"

    if "first 10" in q or "top 10 records" in q:
        return "SELECT * FROM uploaded_data LIMIT 10"

    if "column" in q and any(
        k in q for k in ["name", "show", "list", "explore"]
    ):
        return "SELECT * FROM uploaded_data LIMIT 1"

    return None


def generate_sql(question: str, schema: str):

    # 1) Simple questions: no AI needed
    instant = quick_sql(question)
    if instant:
        return instant

    # 2) Everything else: ask Gemini, trying several models
    prompt = f"""
You are an expert SQLite SQL query generator.
Convert the question into one valid SQLite SELECT query.

TABLE: uploaded_data
SCHEMA: {schema}

QUESTION: {question}

RULES:
- Only SELECT (or WITH ... SELECT). Never modify data.
- Use only the uploaded_data table and the columns in the schema.
- No explanations, no Markdown fences. Return only the SQL.
- Limit large result sets to 200 rows unless it is an aggregate.
"""

    response = None

    for model_name in MODEL_FALLBACKS:
        try:
            print(f"Trying model: {model_name}")
            response = get_gemini_model(model_name).invoke(prompt)
            break
        except HTTPException:
            raise
        except Exception as e:
            print(f"Model {model_name} failed: {e}")

    if response is None:
        raise HTTPException(
            status_code=503,
            detail="Gemini is busy right now. Please try again in a minute."
        )

    sql = response.content

    if isinstance(sql, list):
        sql = "".join(
            item.get("text", "")
            for item in sql
            if isinstance(item, dict)
        )

    sql = str(sql).strip()

    # Remove accidental Markdown formatting
    sql = re.sub(r"^```(?:sql)?\s*", "", sql, flags=re.I)
    sql = re.sub(r"\s*```$", "", sql)

    return sql.strip()


# --------------------------------------------------
# DATABASE HELPERS
# --------------------------------------------------

def get_connection():

    if not DB_PATH.exists():
        raise HTTPException(
            status_code=400,
            detail="No dataset uploaded yet."
        )

    return sqlite3.connect(DB_PATH)


def get_database_schema():

    conn = get_connection()

    try:
        cursor = conn.cursor()

        cursor.execute("PRAGMA table_info(uploaded_data)")

        columns = cursor.fetchall()

        if not columns:
            raise HTTPException(
                status_code=400,
                detail="Dataset table is empty or unavailable."
            )

        schema = []

        for column in columns:
            schema.append(f'"{column[1]}" ({column[2]})')

        return ", ".join(schema)

    finally:
        conn.close()


# --------------------------------------------------
# HOME PAGE
# --------------------------------------------------

@app.get("/")
def home(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={}
    )


# --------------------------------------------------
# DATASET STATUS
# --------------------------------------------------

@app.get("/api/status")
def dataset_status():

    if not DB_PATH.exists():
        return {
            "uploaded": False,
            "filename": None,
            "rows": 0,
            "columns": 0
        }

    conn = get_connection()

    try:
        cursor = conn.cursor()

        cursor.execute("SELECT COUNT(*) FROM uploaded_data")
        row_count = cursor.fetchone()[0]

        cursor.execute("PRAGMA table_info(uploaded_data)")
        column_count = len(cursor.fetchall())

        return {
            "uploaded": True,
            "filename": "Current dataset",
            "rows": row_count,
            "columns": column_count
        }

    finally:
        conn.close()


# --------------------------------------------------
# CSV UPLOAD
# --------------------------------------------------

@app.post("/api/upload")
async def upload_dataset(file: UploadFile = File(...)):

    if not file.filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=400,
            detail="Please upload a CSV file."
        )

    content = await file.read()

    if len(content) == 0:
        raise HTTPException(
            status_code=400,
            detail="Uploaded file is empty."
        )

    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(
            status_code=400,
            detail="File size must be below 10 MB."
        )

    try:
        try:
            df = pd.read_csv(BytesIO(content))
        except UnicodeDecodeError:
            df = pd.read_csv(BytesIO(content), encoding="latin-1")

        if df.empty:
            raise HTTPException(
                status_code=400,
                detail="CSV contains no data rows."
            )

        if len(df.columns) == 0:
            raise HTTPException(
                status_code=400,
                detail="CSV contains no columns."
            )

        # Normalize column names for SQL
        normalized_columns = []

        for index, column in enumerate(df.columns):
            name = str(column).strip().lower()
            name = re.sub(r"[^a-z0-9_]+", "_", name)
            name = re.sub(r"_+", "_", name).strip("_")

            if not name:
                name = f"column_{index + 1}"

            normalized_columns.append(name)

        # Ensure column names are unique
        used_names = set()
        final_columns = []

        for name in normalized_columns:
            original = name
            counter = 2

            while name in used_names:
                name = f"{original}_{counter}"
                counter += 1

            used_names.add(name)
            final_columns.append(name)

        df.columns = final_columns

        # Save the uploaded dataset
        conn = sqlite3.connect(DB_PATH)

        try:
            df.to_sql(
                "uploaded_data",
                conn,
                if_exists="replace",
                index=False
            )
        finally:
            conn.close()

        return {
            "success": True,
            "message": "Dataset uploaded successfully.",
            "filename": file.filename,
            "rows": len(df),
            "columns": len(df.columns),
            "column_names": list(df.columns)
        }

    except HTTPException:
        raise

    except Exception as error:
        raise HTTPException(
            status_code=400,
            detail=f"Unable to process CSV: {str(error)}"
        )


# --------------------------------------------------
# SAFE SQL EXECUTION
# --------------------------------------------------

def execute_sql(sql: str):

    cleaned_sql = sql.strip()

    # Basic first-level validation
    if not re.match(r"^(SELECT|WITH)\b", cleaned_sql, flags=re.I):
        raise HTTPException(
            status_code=400,
            detail="Only SELECT queries are permitted."
        )

    if ";" in cleaned_sql.rstrip(";"):
        raise HTTPException(
            status_code=400,
            detail="Multiple SQL statements are not allowed."
        )

    # Open SQLite in read-only mode
    read_only_path = DB_PATH.as_uri() + "?mode=ro"

    conn = sqlite3.connect(read_only_path, uri=True)

    # Allow only read operations and SELECT-related actions
    allowed_actions = {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
        sqlite3.SQLITE_RECURSIVE
    }

    def authorizer(action, arg1, arg2, database, trigger):

        if action in allowed_actions:
            return sqlite3.SQLITE_OK

        return sqlite3.SQLITE_DENY

    conn.set_authorizer(authorizer)

    try:
        cursor = conn.execute(cleaned_sql)

        columns = [
            description[0]
            for description in cursor.description or []
        ]

        rows = cursor.fetchmany(201)

        truncated = len(rows) > 200
        rows = rows[:200]

        results = []

        for row in rows:
            results.append({
                columns[index]: value
                for index, value in enumerate(row)
            })

        return {
            "columns": columns,
            "rows": results,
            "row_count": len(results),
            "truncated": truncated
        }

    finally:
        conn.close()


# --------------------------------------------------
# ASK REQUEST MODEL
# --------------------------------------------------

class QuestionRequest(BaseModel):

    question: str


# --------------------------------------------------
# ASK AI ENDPOINT
# --------------------------------------------------

@app.post("/api/ask")
def ask_question(request: QuestionRequest):
    try:
        question = request.question.strip()

        if not question:
            raise HTTPException(
                status_code=400,
                detail="Please enter a question."
            )

        if len(question) > 1000:
            raise HTTPException(
                status_code=400,
                detail="Question is too long."
            )

        schema = get_database_schema()

        sql = generate_sql(question, schema)

        result = execute_sql(sql)

        return {
            "success": True,
            "question": question,
            "sql": sql,
            "columns": result["columns"],
            "rows": result["rows"],
            "row_count": result["row_count"],
            "truncated": result["truncated"]
        }

    except HTTPException:
        raise

    except Exception as e:
        print("\n========== API ASK ERROR ==========")
        traceback.print_exc()
        print("ERROR MESSAGE:", str(e))
        print("===================================\n")

        raise HTTPException(
            status_code=500,
            detail=str(e)
        )


# --------------------------------------------------
# RUN APPLICATION
# --------------------------------------------------

if __name__ == "__main__":

    import uvicorn

    uvicorn.run(
        "main:app",
        host="127.0.0.1",
        port=8000,
        reload=True
    )
