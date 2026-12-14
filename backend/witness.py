"""Independent Witness Server (port 8001) holding periodic chain-head hashes in SQLite."""

import os
import sqlite3
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import uvicorn


# Database Configuration

WITNESS_DB_PATH = os.environ.get(
    "WITNESS_DB_PATH",
    os.path.join(os.path.dirname(__file__), "witness.db"),
)


# Database Initialization

def init_db(db_path: str = None):
    path = db_path or WITNESS_DB_PATH

    conn = sqlite3.connect(path)

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS witness_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            chain_head TEXT,
            entry_count INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT
        )
        """
    )

    conn.execute(
        """
        INSERT OR IGNORE INTO witness_state (id, chain_head, entry_count, updated_at)
        VALUES (1, NULL, 0, NULL)
        """
    )

    conn.commit()
    conn.close()


# Database Read Operations

def read_state() -> dict:
    init_db()

    conn = sqlite3.connect(WITNESS_DB_PATH)

    row = conn.execute(
        "SELECT chain_head, entry_count, updated_at FROM witness_state WHERE id = 1"
    ).fetchone()

    conn.close()

    if not row:
        return {"chain_head": None, "entry_count": 0, "updated_at": None}

    return {
        "chain_head": row[0],
        "entry_count": row[1],
        "updated_at": row[2],
    }


# Database Write Operations

def write_state(chain_head: str, entry_count: int, updated_at: str) -> dict:
    init_db()

    conn = sqlite3.connect(WITNESS_DB_PATH)

    conn.execute(
        """
        UPDATE witness_state
        SET chain_head = ?, entry_count = ?, updated_at = ?
        WHERE id = 1
        """,
        (chain_head, entry_count, updated_at),
    )

    conn.commit()
    conn.close()

    return {
        "chain_head": chain_head,
        "entry_count": entry_count,
        "updated_at": updated_at,
    }


# Application Lifespan

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


# FastAPI Application Configuration

app = FastAPI(
    title="TurnWise Witness Server",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# API Request Model

class HeadUpdate(BaseModel):
    chain_head: str
    entry_count: int
    updated_at: str


# Witness Server Endpoints

@app.get("/head")
def get_head():
    return read_state()


@app.post("/head")
def set_head(payload: HeadUpdate):
    state = write_state(
        payload.chain_head,
        payload.entry_count,
        payload.updated_at,
    )

    return {"ok": True, **state}


# Application Entry Point

if __name__ == "__main__":
    init_db()

    uvicorn.run(
        app,
        host="127.0.0.1",
        port=8001,
        log_level="warning",
    )
