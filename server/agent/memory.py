"""
Memory - Agent memory and conversation history management
Persistent SQLite-based storage for multi-user conversations.
"""

import sqlite3
from typing import List, Dict
from datetime import datetime
from pathlib import Path
import json
import uuid

from logger import logger


# Database path
DB_PATH = Path(__file__).parent / "memory.db"

# Allowed tables for schema migration safety (Fix #4)
_ALLOWED_TABLES = {"chat_history", "upload_context", "tool_trace", "session_state"}


# ---------------------------------------------------------------------------
# Central connection helper (Fix #1)
# ---------------------------------------------------------------------------


def _get_connection() -> sqlite3.Connection:
    """Return a configured SQLite connection with WAL mode and safe timeout.

    Critical for concurrent Streamlit + FastAPI safety.
    """
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


# ---------------------------------------------------------------------------
# Schema helpers
# ---------------------------------------------------------------------------


def _ensure_column(cursor: sqlite3.Cursor, table_name: str, column_name: str, column_def: str):
    """Add a column to a table if it does not already exist.

    Fix #4: validates table_name and column_name against an internal whitelist
    to prevent accidental migration corruption.
    """
    if table_name not in _ALLOWED_TABLES:
        logger.warning(f"_ensure_column: rejected invalid table_name '{table_name}'")
        raise ValueError(f"Invalid table name for schema migration: {table_name}")

    # Alphanumeric + underscore only for column names
    if not column_name.isidentifier():
        logger.warning(f"_ensure_column: rejected invalid column_name '{column_name}'")
        raise ValueError(f"Invalid column name for schema migration: {column_name}")

    cursor.execute(f"PRAGMA table_info({table_name})")
    existing_columns = {row[1] for row in cursor.fetchall()}
    if column_name not in existing_columns:
        cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_def}")


# ---------------------------------------------------------------------------
# Database initialization
# ---------------------------------------------------------------------------


def init_db():
    """
    Initialize the SQLite database and create tables if they don't exist.
    
    Creates chat_history table with columns:
    - id: Primary key
    - session_id: User session identifier
    - query: User's question
    - response: Bot's answer
    - timestamp: When the interaction occurred
    """
    try:
        with _get_connection() as conn:
            cursor = conn.cursor()
            
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS chat_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    query TEXT NOT NULL,
                    response TEXT NOT NULL,
                    timestamp TEXT NOT NULL
                )
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS upload_context (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    upload_id TEXT,
                    file_name TEXT NOT NULL,
                    file_type TEXT NOT NULL,
                    upload_timestamp TEXT NOT NULL,
                    extracted_summary TEXT NOT NULL,
                    status TEXT NOT NULL,
                    report_address TEXT
                )
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS tool_trace (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    query TEXT NOT NULL,
                    tools_used TEXT NOT NULL,
                    aggregated_result TEXT NOT NULL,
                    timestamp TEXT NOT NULL
                )
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS session_state (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(session_id, key)
                )
            """)
            
            # Create index for faster session queries
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_session_id 
                ON chat_history(session_id)
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_upload_session 
                ON upload_context(session_id)
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_trace_session 
                ON tool_trace(session_id)
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_session_state 
                ON session_state(session_id)
            """)

            _ensure_column(cursor, "upload_context", "upload_id", "TEXT")
            _ensure_column(cursor, "upload_context", "report_address", "TEXT")
            
            conn.commit()
        
        logger.info(f"Database initialized at {DB_PATH}")
        
    except Exception as e:
        logger.exception("Error initializing database")
        raise


def save_memory(session_id: str, query: str, response: str):
    """
    Save a conversation turn to the database.
    
    Args:
        session_id: Unique identifier for the user session
        query: User's question
        response: Bot's response
    """
    try:
        with _get_connection() as conn:
            cursor = conn.cursor()
            
            timestamp = datetime.now().isoformat()
            
            cursor.execute("""
                INSERT INTO chat_history (session_id, query, response, timestamp)
                VALUES (?, ?, ?, ?)
            """, (session_id, query, response, timestamp))
            
            conn.commit()
        
        logger.debug(f"Saved memory for session: {session_id}")
        
    except Exception as e:
        logger.exception(f"Error saving memory for session {session_id}")
        raise


def get_memory(session_id: str, limit: int = 3) -> List[Dict[str, str]]:
    """
    Retrieve recent conversation history for a session.
    
    Args:
        session_id: User session identifier
        limit: Maximum number of recent interactions to return (default: 3)
        
    Returns:
        List of conversation turns in format:
        [
            {"q": "user question", "r": "bot response"},
            ...
        ]
        Ordered from oldest to newest (last 3)
    """
    try:
        with _get_connection() as conn:
            cursor = conn.cursor()
            
            cursor.execute("""
                SELECT query, response 
                FROM chat_history 
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT ?
            """, (session_id, limit))
            
            rows = cursor.fetchall()
        
        # Reverse to get chronological order (oldest to newest)
        memory = [{"q": row[0], "r": row[1]} for row in reversed(rows)]
        
        logger.info(f"SQLite memory fetch | session_id={session_id} rows={len(memory)}")
        
        return memory
        
    except Exception as e:
        logger.exception(f"Error retrieving memory for session {session_id}")
        return []


def clear_session_memory(session_id: str):
    """
    Clear all conversation history for a specific session.
    
    Args:
        session_id: User session identifier
    """
    try:
        with _get_connection() as conn:
            cursor = conn.cursor()
            
            # Fix #3: accumulate deleted rows across all 3 tables
            total_deleted = 0

            cursor.execute("""
                DELETE FROM chat_history
                WHERE session_id = ?
            """, (session_id,))
            total_deleted += cursor.rowcount

            cursor.execute("""
                DELETE FROM upload_context
                WHERE session_id = ?
            """, (session_id,))
            total_deleted += cursor.rowcount

            cursor.execute("""
                DELETE FROM tool_trace
                WHERE session_id = ?
            """, (session_id,))
            total_deleted += cursor.rowcount
            
            conn.commit()
        
        logger.info(f"Cleared {total_deleted} rows for session: {session_id}")
        
    except Exception as e:
        logger.exception(f"Error clearing memory for session {session_id}")
        raise


def save_upload_context(
    session_id: str,
    file_name: str,
    file_type: str,
    upload_timestamp: str,
    extracted_summary: str,
    status: str = "indexed",
    upload_id: str = "",
    report_address: str = "",
):
    try:
        with _get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO upload_context (
                    session_id, upload_id, file_name, file_type, upload_timestamp, extracted_summary, status, report_address
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    upload_id or f"upload_{uuid.uuid4().hex[:16]}",
                    file_name,
                    file_type,
                    upload_timestamp,
                    extracted_summary,
                    status,
                    report_address,
                ),
            )
            conn.commit()
    except Exception:
        logger.exception(f"Error saving upload context for session {session_id}")


def get_last_upload_context(session_id: str) -> Dict:
    try:
        with _get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT upload_id, file_name, file_type, upload_timestamp, extracted_summary, status, report_address
                FROM upload_context
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (session_id,),
            )
            row = cursor.fetchone()
            cursor.execute(
                """
                SELECT COUNT(*)
                FROM upload_context
                WHERE session_id = ?
                """,
                (session_id,),
            )
            count_row = cursor.fetchone()

        if not row:
            logger.info(f"Upload context fetch | session_id={session_id} rows=0")
            return {}
        total_rows = int(count_row[0]) if count_row else 0
        logger.info(
            f"Upload context fetch | session_id={session_id} rows={total_rows} "
            f"selected_upload_id={row[0]} selected_file={row[1]}"
        )
        return {
            "upload_id": row[0],
            "last_uploaded_file": row[1],
            "file_type": row[2],
            "upload_timestamp": row[3],
            "extracted_summary": row[4],
            "status": row[5],
            "report_address": row[6] or "",
        }
    except Exception:
        logger.exception(f"Error fetching upload context for session {session_id}")
        return {}


def get_all_upload_contexts(session_id: str, limit: int = 20) -> List[Dict]:
    try:
        with _get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT upload_id, file_name, file_type, upload_timestamp, extracted_summary, status, report_address
                FROM upload_context
                WHERE session_id = ? AND status = 'indexed'
                ORDER BY id DESC
                LIMIT ?
                """,
                (session_id, limit),
            )
            rows = cursor.fetchall()

        uploads = [
            {
                "upload_id": row[0],
                "file_name": row[1],
                "file_type": row[2],
                "upload_timestamp": row[3],
                "extracted_summary": row[4],
                "status": row[5],
                "report_address": row[6] or "",
            }
            for row in rows
        ]
        uploads = list(reversed(uploads))
        logger.info(f"Upload context list fetch | session_id={session_id} uploaded_files_count={len(uploads)}")
        return uploads
    except Exception:
        logger.exception(f"Error fetching upload context list for session {session_id}")
        return []


def save_tool_trace(session_id: str, query: str, tools_used: List[str], aggregated_result: str):
    try:
        with _get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO tool_trace (session_id, query, tools_used, aggregated_result, timestamp)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    query,
                    json.dumps(tools_used),
                    aggregated_result[:3000],
                    datetime.now().isoformat(),
                ),
            )
            conn.commit()
    except Exception:
        logger.exception(f"Error saving tool trace for session {session_id}")


def get_last_tool_trace(session_id: str) -> Dict:
    try:
        with _get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT query, tools_used, aggregated_result, timestamp
                FROM tool_trace
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (session_id,),
            )
            row = cursor.fetchone()

        if not row:
            return {}
        tools_used = []
        try:
            tools_used = json.loads(row[1])
        except Exception:
            tools_used = []
        return {
            "query": row[0],
            "tools_used": tools_used,
            "aggregated_result": row[2],
            "timestamp": row[3],
        }
    except Exception:
        logger.exception(f"Error fetching tool trace for session {session_id}")
        return {}


def save_session_state(session_id: str, key: str, value) -> None:
    if not session_id or not key:
        raise ValueError("save_session_state requires session_id and key")

    payload = value
    if isinstance(value, (dict, list)):
        payload = json.dumps(value)
    else:
        payload = str(value)

    try:
        with _get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO session_state (session_id, key, value, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(session_id, key) DO UPDATE SET
                    value=excluded.value,
                    updated_at=excluded.updated_at
                """,
                (session_id, key, payload, datetime.now().isoformat()),
            )
            conn.commit()
    except Exception:
        logger.exception(f"Error saving session state for session {session_id}")
        raise


def get_session_state(session_id: str, keys: List[str] | None = None) -> Dict[str, str]:
    if not session_id:
        return {}

    with _get_connection() as conn:
        cursor = conn.cursor()
        if keys:
            placeholders = ",".join("?" for _ in keys)
            cursor.execute(
                f"""
                SELECT key, value
                FROM session_state
                WHERE session_id = ? AND key IN ({placeholders})
                """,
                (session_id, *keys),
            )
        else:
            cursor.execute(
                """
                SELECT key, value
                FROM session_state
                WHERE session_id = ?
                """,
                (session_id,),
            )
        rows = cursor.fetchall()

    state: Dict[str, str] = {}
    for row in rows:
        state_key = row[0]
        raw_value = row[1]
        try:
            state[state_key] = json.loads(raw_value)
        except json.JSONDecodeError:
            state[state_key] = raw_value

    return state


def get_all_sessions() -> List[str]:
    """
    Get list of all unique session IDs across all tables.

    Fix #5: UNIONs chat_history, upload_context, and tool_trace
    for complete admin/debug coverage.
    
    Returns:
        List of session IDs
    """
    try:
        with _get_connection() as conn:
            cursor = conn.cursor()
            
            cursor.execute("""
                SELECT DISTINCT session_id FROM (
                    SELECT session_id FROM chat_history
                    UNION
                    SELECT session_id FROM upload_context
                    UNION
                    SELECT session_id FROM tool_trace
                )
                ORDER BY session_id
            """)
            
            sessions = [row[0] for row in cursor.fetchall()]
        
        return sessions
        
    except Exception as e:
        logger.exception("Error retrieving sessions")
        return []


# Initialize database on module import
init_db()
