"""TurnWise Ward Gateway: Ingestion, Dose Engine, Turn Validator, Hash-Chained Ledger & WebSocket."""
import csv
import hashlib
import hmac
import io
import json
import os
import sqlite3
import urllib.request
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Dict, List, Optional, Set

from fastapi import FastAPI, HTTPException, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
import uvicorn

DB_PATH = os.environ.get(
    "TURNWISE_DB_PATH",
    os.path.join(os.path.dirname(__file__), "turnwise.db"),
)
WITNESS_URL = os.environ.get("WITNESS_URL", "http://127.0.0.1:8001/head")
DEVICE_SECRET = b"turnwise-mvp-shared-key-2026"

DEFAULT_CONFIG = {
    "turn_interval_sec": 7200,
    "relief_required_sec": 900,
    "centroid_shift_min": 0.14,
}

DEFAULT_WARD_BEDS = [
    ("Ward_A_Bed_01", "esp32-bed-01", "Patient A-01 (Stroke)"),
    ("Ward_A_Bed_02", "esp32-bed-02", "Patient A-02 (ICU)"),
    ("Ward_A_Bed_03", "esp32-bed-03", "Patient A-03 (Spinal)"),
    ("Ward_A_Bed_04", "esp32-bed-04", "Patient A-04 (Neuro)"),
    ("Ward_A_Bed_05", "esp32-bed-05", "Patient A-05 (Ortho)"),
    ("Ward_A_Bed_06", "esp32-bed-06", "Patient A-06 (Elderly)"),
]

# In-memory live ward state (synced with SQLite)
beds: Dict[str, dict] = {}
last_counters: Dict[str, int] = {}
security_events: List[dict] = []
clients: Set[WebSocket] = set()
sim_control = {"time_scale": 60, "pending_commands": []}
_initialized_db_path: Optional[str] = None


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _create_ledger_triggers(conn: sqlite3.Connection):
    conn.execute(
        """
        CREATE TRIGGER IF NOT EXISTS prevent_turn_ledger_update
        BEFORE UPDATE ON turn_ledger
        BEGIN
            SELECT RAISE(ABORT, 'turn_ledger is append-only: UPDATE forbidden');
        END
        """
    )
    conn.execute(
        """
        CREATE TRIGGER IF NOT EXISTS prevent_turn_ledger_delete
        BEFORE DELETE ON turn_ledger
        BEGIN
            SELECT RAISE(ABORT, 'turn_ledger is append-only: DELETE forbidden');
        END
        """
    )


def init_db():
    global _initialized_db_path
    conn = get_conn()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS devices (
            device_id TEXT PRIMARY KEY,
            bed_id TEXT NOT NULL,
            last_counter INTEGER NOT NULL DEFAULT -1,
            baseline_grid_json TEXT,
            calibrated_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ward_assignments (
            bed_id TEXT PRIMARY KEY,
            pseudonymous_id TEXT NOT NULL,
            consent_recorded INTEGER NOT NULL DEFAULT 0,
            consent_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS dose_state (
            bed_id TEXT PRIMARY KEY,
            sacrum_loaded_sec INTEGER NOT NULL DEFAULT 0,
            sacrum_unloaded_sec INTEGER NOT NULL DEFAULT 0,
            current_pose TEXT NOT NULL DEFAULT 'supine',
            alert_raised_at TEXT,
            status TEXT NOT NULL DEFAULT 'SAFE',
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS telemetry_summaries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bed_id TEXT NOT NULL,
            device_id TEXT NOT NULL,
            counter INTEGER NOT NULL,
            timestamp TEXT NOT NULL,
            centroid_x REAL NOT NULL,
            centroid_y REAL NOT NULL,
            inferred_pose TEXT NOT NULL,
            sacrum_loaded_sec INTEGER NOT NULL,
            sacrum_unloaded_sec INTEGER NOT NULL,
            moisture_sacrum REAL NOT NULL,
            temp_sacrum REAL NOT NULL,
            temp_heels REAL NOT NULL,
            buffered INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS turn_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bed_id TEXT NOT NULL,
            patient_alias TEXT NOT NULL,
            event_type TEXT NOT NULL,
            timestamp TEXT NOT NULL,
            nurse_id TEXT NOT NULL,
            sacrum_unloaded_sec INTEGER NOT NULL,
            before_snapshot TEXT NOT NULL,
            after_snapshot TEXT NOT NULL,
            prev_hash TEXT NOT NULL,
            entry_hash TEXT NOT NULL,
            alert_to_turn_sec REAL
        )
        """
    )
    _create_ledger_triggers(conn)
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(turn_ledger)").fetchall()]
    if "alert_to_turn_sec" not in cols:
        conn.execute("ALTER TABLE turn_ledger ADD COLUMN alert_to_turn_sec REAL")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS security_audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            bed_id TEXT,
            device_id TEXT,
            reason TEXT NOT NULL,
            detail TEXT,
            counter INTEGER
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS hospital_config (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS bed_sleep_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bed_id TEXT NOT NULL,
            pose TEXT NOT NULL,
            grid_json TEXT NOT NULL,
            centroid_x REAL NOT NULL,
            centroid_y REAL NOT NULL,
            moisture_sacrum REAL NOT NULL,
            temp_sacrum REAL NOT NULL,
            duration_sec INTEGER NOT NULL,
            clinical_note TEXT NOT NULL,
            timestamp TEXT NOT NULL
        )
        """
    )

    now = datetime.now(timezone.utc).isoformat()
    for k, v in DEFAULT_CONFIG.items():
        conn.execute(
            "INSERT OR IGNORE INTO hospital_config (key, value, updated_at) VALUES (?, ?, ?)",
            (k, str(v), now),
        )

    for bed_id, dev_id, alias in DEFAULT_WARD_BEDS:
        conn.execute(
            "INSERT OR IGNORE INTO devices (device_id, bed_id, last_counter) VALUES (?, ?, -1)",
            (dev_id, bed_id),
        )
        conn.execute(
            "INSERT OR IGNORE INTO ward_assignments (bed_id, pseudonymous_id, consent_recorded, consent_at) VALUES (?, ?, 1, ?)",
            (bed_id, alias, now),
        )

    hist_count = conn.execute("SELECT COUNT(*) FROM bed_sleep_history").fetchone()[0]
    if hist_count == 0:
        for bed_id, _, _ in DEFAULT_WARD_BEDS:
            seed_rows = [
                ("right_lateral", 0.72, 0.48, 0.14, 36.4, 1320, "Right lateral rest — sacrum unloaded 22m, skin temp normal."),
                ("supine", 0.50, 0.51, 0.24, 36.9, 6900, "Supine sleep — sustained load on sacrum & heels; turn due soon."),
                ("left_lateral", 0.28, 0.49, 0.16, 36.5, 1080, "Left lateral turn — pressure centroid shifted left; sacrum decompressed 18m."),
            ]
            for pose, cx, cy, moist, temp, dur, note in seed_rows:
                g = _make_seed_grid(pose)
                conn.execute(
                    "INSERT INTO bed_sleep_history (bed_id, pose, grid_json, centroid_x, centroid_y, moisture_sacrum, temp_sacrum, duration_sec, clinical_note, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (bed_id, pose, json.dumps(g), cx, cy, moist, temp, dur, note, now),
                )

    conn.commit()
    conn.close()
    _initialized_db_path = DB_PATH
    _hydrate_memory_from_db()


def ensure_db():
    if _initialized_db_path != DB_PATH or not os.path.exists(DB_PATH):
        init_db()


def _hydrate_memory_from_db():
    beds.clear()
    last_counters.clear()
    security_events.clear()

    conn = get_conn()
    for row in conn.execute("SELECT device_id, bed_id, last_counter, calibrated_at FROM devices").fetchall():
        last_counters[row["device_id"]] = row["last_counter"]

    assignments = {
        r["bed_id"]: dict(r)
        for r in conn.execute("SELECT bed_id, pseudonymous_id, consent_recorded, consent_at FROM ward_assignments").fetchall()
    }
    devices_by_bed = {
        r["bed_id"]: dict(r)
        for r in conn.execute("SELECT device_id, bed_id, baseline_grid_json, calibrated_at FROM devices").fetchall()
    }

    for r in conn.execute("SELECT * FROM dose_state").fetchall():
        bid = r["bed_id"]
        assign = assignments.get(bid, {})
        dev = devices_by_bed.get(bid, {})
        beds[bid] = {
            "bed_id": bid,
            "patient_alias": assign.get("pseudonymous_id", bid),
            "device_id": dev.get("device_id", ""),
            "counter": last_counters.get(dev.get("device_id", ""), 0),
            "timestamp": r["updated_at"],
            "grid_16x8": [[0.04 for _ in range(8)] for _ in range(16)],
            "centroid_x": 0.5,
            "centroid_y": 0.5,
            "inferred_pose": r["current_pose"],
            "sacrum_loaded_sec": r["sacrum_loaded_sec"],
            "sacrum_unloaded_sec": r["sacrum_unloaded_sec"],
            "moisture_sacrum": 0.15,
            "temp_sacrum": 36.5,
            "temp_heels": 35.3,
            "buffered": False,
            "turn_ready": False,
            "centroid_shifted": False,
            "before_snapshot": None,
            "status": r["status"],
            "alert_raised_at": r["alert_raised_at"],
            "calibrated": bool(dev.get("calibrated_at")),
            "calibrated_at": dev.get("calibrated_at"),
            "consent_recorded": bool(assign.get("consent_recorded", 0)),
        }

    sec_rows = conn.execute(
        "SELECT timestamp, bed_id, device_id, reason, detail, counter FROM security_audit_log ORDER BY id DESC LIMIT 20"
    ).fetchall()
    for sr in reversed(sec_rows):
        reason_str = sr["reason"] if not sr["detail"] else f"{sr['reason']} ({sr['detail']})"
        security_events.append({
            "time": sr["timestamp"],
            "bed_id": sr["bed_id"],
            "device_id": sr["device_id"],
            "reason": reason_str,
            "counter": sr["counter"],
        })
    conn.close()


def get_hospital_config() -> dict:
    ensure_db()
    conn = get_conn()
    rows = conn.execute("SELECT key, value FROM hospital_config").fetchall()
    conn.close()
    cfg = dict(DEFAULT_CONFIG)
    for r in rows:
        k, v = r["key"], r["value"]
        if k in ("turn_interval_sec", "relief_required_sec"):
            cfg[k] = int(float(v))
        elif k == "centroid_shift_min":
            cfg[k] = float(v)
    return cfg


def get_assignments() -> Dict[str, dict]:
    ensure_db()
    conn = get_conn()
    rows = conn.execute(
        "SELECT bed_id, pseudonymous_id, consent_recorded, consent_at FROM ward_assignments ORDER BY bed_id ASC"
    ).fetchall()
    conn.close()
    return {
        r["bed_id"]: {
            "bed_id": r["bed_id"],
            "pseudonymous_id": r["pseudonymous_id"],
            "consent_recorded": bool(r["consent_recorded"]),
            "consent_at": r["consent_at"],
        }
        for r in rows
    }


def log_security_event(bed_id: Optional[str], device_id: Optional[str], reason: str, detail: Optional[str], counter: Optional[int]):
    ensure_db()
    ts = datetime.now(timezone.utc).isoformat()
    conn = get_conn()
    conn.execute(
        "INSERT INTO security_audit_log (timestamp, bed_id, device_id, reason, detail, counter) VALUES (?, ?, ?, ?, ?, ?)",
        (ts, bed_id, device_id, reason, detail, counter),
    )
    conn.commit()
    conn.close()
    reason_str = reason if not detail else f"{reason} ({detail})"
    security_events.append({
        "time": ts,
        "bed_id": bed_id,
        "device_id": device_id,
        "reason": reason_str,
        "counter": counter,
    })


def compute_entry_hash(
    bed_id, patient_alias, event_type, timestamp, nurse_id,
    sacrum_unloaded_sec, before_snapshot, after_snapshot, prev_hash
) -> str:
    payload = json.dumps({
        "bed_id": bed_id,
        "patient_alias": patient_alias,
        "event_type": event_type,
        "timestamp": timestamp,
        "nurse_id": nurse_id,
        "sacrum_unloaded_sec": sacrum_unloaded_sec,
        "before_snapshot": before_snapshot,
        "after_snapshot": after_snapshot,
        "prev_hash": prev_hash,
    }, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def verify_signature(device_id: str, counter: int, timestamp: str, signature: str) -> bool:
    msg = f"{device_id}:{counter}:{timestamp}".encode("utf-8")
    expected = hmac.new(DEVICE_SECRET, msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def push_witness(chain_head: str, count: int, ts: str):
    try:
        data = json.dumps({"chain_head": chain_head, "entry_count": count, "updated_at": ts}).encode("utf-8")
        req = urllib.request.Request(WITNESS_URL, data=data, headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=1.5)
    except Exception:
        pass


def fetch_witness() -> dict:
    try:
        with urllib.request.urlopen(WITNESS_URL, timeout=1.5) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return {"chain_head": None, "entry_count": 0, "offline": True}


class BedTelemetry(BaseModel):
    bed_id: str
    patient_alias: str
    device_id: str
    counter: int
    timestamp: str
    signature: str
    grid_16x8: List[List[float]]
    centroid_x: float
    centroid_y: float
    inferred_pose: str
    sacrum_loaded_sec: int
    sacrum_unloaded_sec: int
    moisture_sacrum: float
    temp_sacrum: float
    temp_heels: float
    buffered: bool = False
    timer_remaining_sec: int = 30
    timer_interval_sec: int = 30
    nurse_visiting: bool = False


class ConfirmTurnReq(BaseModel):
    bed_id: str
    nurse_id: str = "nurse_ananya"


class SimCommandReq(BaseModel):
    bed_id: str
    action: str  # valid_turn | fake_nudge | offline_cut | replay_attack | reset_overdue | set_timer | set_all_timers | set_speed
    time_scale: Optional[int] = None
    timer_sec: Optional[int] = None


class CalibrateReq(BaseModel):
    baseline_grid: Optional[List[List[float]]] = None


class AssignBedReq(BaseModel):
    pseudonymous_id: str = Field(..., min_length=1, max_length=120)
    consent_recorded: bool = True


class ThresholdsReq(BaseModel):
    turn_interval_sec: Optional[int] = Field(default=None, ge=60, le=86400)
    relief_required_sec: Optional[int] = Field(default=None, ge=10, le=7200)
    centroid_shift_min: Optional[float] = Field(default=None, ge=0.01, le=0.5)


class RegisterDeviceReq(BaseModel):
    device_id: str
    bed_id: str


def verify_chain() -> dict:
    ensure_db()
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, bed_id, patient_alias, event_type, timestamp, nurse_id, sacrum_unloaded_sec, before_snapshot, after_snapshot, prev_hash, entry_hash FROM turn_ledger ORDER BY id ASC"
    ).fetchall()
    conn.close()

    prev = "GENESIS"
    broken_ids = []
    for r in rows:
        expected = compute_entry_hash(
            r["bed_id"], r["patient_alias"], r["event_type"], r["timestamp"],
            r["nurse_id"], r["sacrum_unloaded_sec"], r["before_snapshot"], r["after_snapshot"], prev
        )
        if r["prev_hash"] != prev or r["entry_hash"] != expected:
            broken_ids.append(r["id"])
        prev = r["entry_hash"]

    witness = fetch_witness()
    witness_match = True
    if rows and witness.get("chain_head") is not None:
        witness_match = (witness["chain_head"] == rows[-1]["entry_hash"] and witness["entry_count"] == len(rows))

    return {
        "valid": (len(broken_ids) == 0 and witness_match),
        "total_entries": len(rows),
        "broken_ids": broken_ids,
        "chain_head": rows[-1]["entry_hash"] if rows else "GENESIS",
        "witness": witness,
        "witness_match": witness_match,
    }


def get_ledger(limit: int = 30) -> List[dict]:
    ensure_db()
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, bed_id, patient_alias, event_type, timestamp, nurse_id, sacrum_unloaded_sec, before_snapshot, after_snapshot, prev_hash, entry_hash FROM turn_ledger ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    conn.close()
    out = []
    for r in rows:
        out.append({
            "id": r["id"],
            "bed_id": r["bed_id"],
            "patient_alias": r["patient_alias"],
            "event_type": r["event_type"],
            "timestamp": r["timestamp"],
            "nurse_id": r["nurse_id"],
            "sacrum_unloaded_sec": r["sacrum_unloaded_sec"],
            "before_snapshot": json.loads(r["before_snapshot"]),
            "after_snapshot": json.loads(r["after_snapshot"]),
            "prev_hash": r["prev_hash"],
            "entry_hash": r["entry_hash"],
        })
    return out


def compute_ward_metrics() -> dict:
    ensure_db()
    conn = get_conn()
    buffered_row = conn.execute(
        "SELECT COUNT(*) FROM telemetry_summaries WHERE buffered = 1"
    ).fetchone()
    rejected_row = conn.execute(
        "SELECT COUNT(*) FROM security_audit_log"
    ).fetchone()
    ledger_count_row = conn.execute(
        "SELECT COUNT(*) FROM turn_ledger"
    ).fetchone()
    avg_resp_row = conn.execute(
        "SELECT AVG(alert_to_turn_sec) FROM turn_ledger WHERE alert_to_turn_sec IS NOT NULL"
    ).fetchone()
    overdue_beds_count = sum(1 for b in beds.values() if b.get("status") == "OVERDUE")
    active_beds = len(beds)
    if active_beds > 0:
        compliant_beds = sum(1 for b in beds.values() if b.get("status") != "OVERDUE")
        turn_compliance_pct = round((compliant_beds / active_beds) * 100.0, 1)
    else:
        turn_compliance_pct = 100.0

    avg_alert_to_turn_min = round((avg_resp_row[0] / 60.0), 1) if (avg_resp_row and avg_resp_row[0] is not None) else 0.0
    total_turns = ledger_count_row[0] if ledger_count_row else 0
    # Alerts per patient day: active overdue + confirmed turns that had alerts, normalized per active bed
    alert_turns_row = conn.execute(
        "SELECT COUNT(*) FROM turn_ledger WHERE alert_to_turn_sec IS NOT NULL"
    ).fetchone()
    total_alerts = overdue_beds_count + (alert_turns_row[0] if alert_turns_row else 0)
    alerts_per_patient_day = round(total_alerts / max(1, active_beds), 2)

    conn.close()
    return {
        "turn_compliance_pct": turn_compliance_pct,
        "avg_alert_to_turn_min": avg_alert_to_turn_min,
        "alerts_per_patient_day": alerts_per_patient_day,
        "buffered_packets_synced": buffered_row[0] if buffered_row else 0,
        "rejected_packets_count": rejected_row[0] if rejected_row else 0,
        "total_turns_confirmed": total_turns,
    }


PATIENT_PROFILES = {
    "Ward_A_Bed_01": {"age": 64, "diagnosis": "Post-Stroke Hemiparesis", "preferred_side": "Left Lateral", "personalized_plan": "Avoid prolonged supine; use 30-degree wedge pillow under right hip."},
    "Ward_A_Bed_02": {"age": 52, "diagnosis": "ICU Post-Op Recovery", "preferred_side": "Right Lateral", "personalized_plan": "Monitor sacral moisture closely; 15 min decompression every turn."},
    "Ward_A_Bed_03": {"age": 47, "diagnosis": "Thoracic Spinal Injury", "preferred_side": "Log-Roll Alternating", "personalized_plan": "Two-person log-roll turn; keep spine aligned and heels elevated."},
    "Ward_A_Bed_04": {"age": 71, "diagnosis": "Neurological Observation", "preferred_side": "Left Lateral", "personalized_plan": "High Braden risk; check sacral temperature at every 2-hour turn."},
    "Ward_A_Bed_05": {"age": 58, "diagnosis": "Pelvic / Hip Fracture", "preferred_side": "Right Lateral", "personalized_plan": "Gentle offloading; avoid pressure on left trochanter."},
    "Ward_A_Bed_06": {"age": 79, "diagnosis": "Frail Elderly Care", "preferred_side": "Alternating Lateral", "personalized_plan": "Fragile skin; verify full centroid shift after every pillow adjustment."},
}


def _make_seed_grid(pose: str) -> List[List[float]]:
    import math
    grid = [[0.04 for _ in range(8)] for _ in range(16)]
    col_c = 3.5 if pose == "supine" else (1.6 if pose == "left_lateral" else 5.4)
    zones = [(3.2, col_c, 0.80, 1.3), (7.5, col_c, 0.94, 1.5), (13.0, col_c, 0.72, 1.1)]
    for r in range(16):
        for c in range(8):
            v = 0.05 + sum(
                amp * math.exp(
                    -(((r - zr) ** 2) / (rad * 1.4) + ((c - zc) ** 2) / rad)
                )
                for zr, zc, amp, rad in zones
            )
            grid[r][c] = round(min(1.0, max(0.0, v)), 3)
    return grid


def _build_clinical_summary(b: dict, status: str) -> dict:
    pose = b.get("inferred_pose", "supine")
    loaded = b.get("sacrum_loaded_sec", 0)
    unloaded = b.get("sacrum_unloaded_sec", 0)
    moist = b.get("moisture_sacrum", 0.15)
    temp = b.get("temp_sacrum", 36.5)

    pose_desc = {
        "supine": "Lying flat on back (supine)",
        "left_lateral": "Resting on left side (left lateral)",
        "right_lateral": "Resting on right side (right lateral)",
    }.get(pose, pose)

    if status == "OVERDUE":
        condition = f"High sacral pressure dose ({loaded // 60}m continuous load). Immediate repositioning needed."
        action = "Reposition to lateral side & maintain >=15m sacral decompression."
    elif status == "TURN_READY":
        condition = f"Sacrum decompressed for {unloaded // 60}m with verified centroid shift."
        action = "Tap 'Confirm Turn & Sign Ledger' to record verified care."
    elif status == "DUE_SOON":
        condition = f"Approaching 2-hour turn threshold ({loaded // 60}m loaded)."
        action = "Prepare bedside turn within the next 15–30 minutes."
    else:
        condition = "Pressure distribution within safe limits."
        action = "Continue routine 1s mat monitoring."

    skin_risk = "Elevated moisture/warmth at sacrum" if (moist >= 0.30 or temp >= 37.0) else "Skin moisture & temperature stable"
    return {
        "doing": pose_desc,
        "condition": condition,
        "skin_risk": skin_risk,
        "recommended_action": action,
    }


def _get_sleep_history(limit_per_bed: int = 6) -> Dict[str, List[dict]]:
    conn = get_conn()
    rows = conn.execute(
        """
        SELECT id, bed_id, pose, grid_json, centroid_x, centroid_y,
               moisture_sacrum, temp_sacrum, duration_sec, clinical_note, timestamp
        FROM (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY bed_id ORDER BY id DESC) AS row_num
            FROM bed_sleep_history
        )
        WHERE row_num <= ?
        ORDER BY id DESC
        """,
        (limit_per_bed,),
    ).fetchall()
    conn.close()
    grouped: Dict[str, List[dict]] = {}
    for r in rows:
        bid = r["bed_id"]
        lst = grouped.setdefault(bid, [])
        lst.append({
            "id": r["id"],
            "bed_id": bid,
            "pose": r["pose"],
            "grid_16x8": json.loads(r["grid_json"]),
            "centroid_x": r["centroid_x"],
            "centroid_y": r["centroid_y"],
            "moisture_sacrum": r["moisture_sacrum"],
            "temp_sacrum": r["temp_sacrum"],
            "duration_sec": r["duration_sec"],
            "clinical_note": r["clinical_note"],
            "timestamp": r["timestamp"],
        })
    return grouped


def _classify_bed_status(loaded: int, turn_ready: bool, cfg: dict):
    turn_interval = cfg["turn_interval_sec"]
    due_soon_threshold = int(turn_interval * 0.75)
    if turn_ready:
        return "TURN_READY", 1
    if loaded >= turn_interval:
        return "OVERDUE", 3
    if loaded >= due_soon_threshold:
        return "DUE_SOON", 2
    return "SAFE", 0


def build_state_snapshot() -> dict:
    ensure_db()
    cfg = get_hospital_config()
    assignments = get_assignments()

    queue = []
    for bid, b in sorted(beds.items()):
        loaded = b["sacrum_loaded_sec"]
        unloaded = b["sacrum_unloaded_sec"]
        status, urgency = _classify_bed_status(loaded, b["turn_ready"], cfg)
        b["status"] = status
        b["clinical_summary"] = _build_clinical_summary(b, status)
        b["patient_profile"] = PATIENT_PROFILES.get(bid, {
            "age": 60, "diagnosis": "Inpatient Monitoring", "preferred_side": "Alternating Lateral",
            "personalized_plan": "Standard 2-hour repositioning with >=15 min sacral decompression."
        })
        if bid in assignments:
            b["patient_alias"] = assignments[bid]["pseudonymous_id"]
            b["consent_recorded"] = assignments[bid]["consent_recorded"]
        queue.append({
            "bed_id": bid,
            "patient_alias": b["patient_alias"],
            "status": status,
            "urgency": urgency,
            "sacrum_loaded_sec": loaded,
            "sacrum_unloaded_sec": unloaded,
            "turn_ready": b["turn_ready"],
            "inferred_pose": b["inferred_pose"],
        })
    queue.sort(key=lambda x: (-x["urgency"], -x["sacrum_loaded_sec"]))
    return {
        "beds": beds,
        "queue": queue,
        "ledger": get_ledger(25),
        "audit": verify_chain(),
        "security_events": security_events[-10:],
        "time_scale": sim_control["time_scale"],
        "metrics": compute_ward_metrics(),
        "hospital_config": cfg,
        "assignments": assignments,
        "sleep_history": _get_sleep_history(6),
    }


async def broadcast_state():
    if not clients:
        return
    payload = json.dumps(build_state_snapshot())
    dead = []
    for ws in list(clients):
        try:
            await ws.send_text(payload)
        except Exception:
            dead.append(ws)
    for d in dead:
        clients.discard(d)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="TurnWise Ward Gateway", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.post("/devices/register")
def register_device(req: RegisterDeviceReq):
    ensure_db()
    conn = get_conn()
    conn.execute(
        "INSERT OR REPLACE INTO devices (device_id, bed_id, last_counter) VALUES (?, ?, COALESCE((SELECT last_counter FROM devices WHERE device_id = ?), -1))",
        (req.device_id, req.bed_id, req.device_id),
    )
    conn.commit()
    conn.close()
    last_counters.setdefault(req.device_id, -1)
    return {"ok": True, "device_id": req.device_id, "bed_id": req.bed_id}


@app.post("/ingest")
async def ingest(t: BedTelemetry):
    ensure_db()
    if not verify_signature(t.device_id, t.counter, t.timestamp, t.signature):
        log_security_event(t.bed_id, t.device_id, "INVALID_SIGNATURE", None, t.counter)
        await broadcast_state()
        raise HTTPException(status_code=401, detail="Invalid device signature")

    conn = get_conn()
    dev_row = conn.execute(
        "SELECT device_id, bed_id, last_counter, calibrated_at FROM devices WHERE device_id = ?",
        (t.device_id,),
    ).fetchone()
    if not dev_row:
        conn.close()
        log_security_event(t.bed_id, t.device_id, "UNREGISTERED_DEVICE", f"unknown device {t.device_id}", t.counter)
        await broadcast_state()
        raise HTTPException(status_code=403, detail="Unregistered device")

    prev_c = max(dev_row["last_counter"], last_counters.get(t.device_id, -1))
    if t.counter <= prev_c:
        conn.close()
        log_security_event(t.bed_id, t.device_id, "REPLAY_REJECTED", f"counter {t.counter} <= {prev_c}", t.counter)
        await broadcast_state()
        raise HTTPException(status_code=409, detail="Replayed or out-of-order counter")

    conn.execute(
        "UPDATE devices SET last_counter = ?, bed_id = ? WHERE device_id = ?",
        (t.counter, t.bed_id, t.device_id),
    )
    last_counters[t.device_id] = t.counter

    cfg = get_hospital_config()
    prev_bed = beds.get(t.bed_id)
    before_snap = prev_bed.get("before_snapshot") if prev_bed else None
    if t.sacrum_loaded_sec > 0 and (before_snap is None or t.inferred_pose == "supine"):
        before_snap = {
            "grid_16x8": t.grid_16x8,
            "centroid_x": t.centroid_x,
            "centroid_y": t.centroid_y,
            "pose": t.inferred_pose,
            "sacrum_loaded_sec": t.sacrum_loaded_sec,
            "timestamp": t.timestamp,
        }

    centroid_shifted = abs(t.centroid_x - 0.5) >= cfg["centroid_shift_min"]
    turn_ready = centroid_shifted and (t.sacrum_unloaded_sec >= cfg["relief_required_sec"])
    status, _ = _classify_bed_status(t.sacrum_loaded_sec, turn_ready, cfg)

    dose_row = conn.execute(
        "SELECT alert_raised_at FROM dose_state WHERE bed_id = ?",
        (t.bed_id,),
    ).fetchone()
    alert_raised_at = dose_row["alert_raised_at"] if dose_row else None
    now = datetime.now(timezone.utc).isoformat()
    if status == "OVERDUE" and not alert_raised_at:
        alert_raised_at = t.timestamp

    conn.execute(
        """
        INSERT INTO dose_state (bed_id, sacrum_loaded_sec, sacrum_unloaded_sec, current_pose, alert_raised_at, status, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(bed_id) DO UPDATE SET
            sacrum_loaded_sec = excluded.sacrum_loaded_sec,
            sacrum_unloaded_sec = excluded.sacrum_unloaded_sec,
            current_pose = excluded.current_pose,
            alert_raised_at = excluded.alert_raised_at,
            status = excluded.status,
            updated_at = excluded.updated_at
        """,
        (t.bed_id, t.sacrum_loaded_sec, t.sacrum_unloaded_sec, t.inferred_pose, alert_raised_at, status, now),
    )

    conn.execute(
        """
        INSERT INTO telemetry_summaries (
            bed_id, device_id, counter, timestamp, centroid_x, centroid_y,
            inferred_pose, sacrum_loaded_sec, sacrum_unloaded_sec,
            moisture_sacrum, temp_sacrum, temp_heels, buffered, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            t.bed_id, t.device_id, t.counter, t.timestamp, t.centroid_x, t.centroid_y,
            t.inferred_pose, t.sacrum_loaded_sec, t.sacrum_unloaded_sec,
            t.moisture_sacrum, t.temp_sacrum, t.temp_heels, 1 if t.buffered else 0, now,
        ),
    )

    if prev_bed and prev_bed.get("inferred_pose") != t.inferred_pose:
        dur = prev_bed.get("sacrum_loaded_sec") or prev_bed.get("sacrum_unloaded_sec") or 0
        note = f"Posture changed to {t.inferred_pose.replace('_', ' ')} — centroid x={t.centroid_x:.2f}, temp {t.temp_sacrum}°C."
        conn.execute(
            "INSERT INTO bed_sleep_history (bed_id, pose, grid_json, centroid_x, centroid_y, moisture_sacrum, temp_sacrum, duration_sec, clinical_note, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (t.bed_id, t.inferred_pose, json.dumps(t.grid_16x8), t.centroid_x, t.centroid_y, t.moisture_sacrum, t.temp_sacrum, dur, note, t.timestamp),
        )

    assign_row = conn.execute(
        "SELECT pseudonymous_id, consent_recorded FROM ward_assignments WHERE bed_id = ?",
        (t.bed_id,),
    ).fetchone()
    conn.commit()
    conn.close()

    patient_alias = assign_row["pseudonymous_id"] if assign_row else t.patient_alias
    consent_recorded = bool(assign_row["consent_recorded"]) if assign_row else False

    beds[t.bed_id] = {
        **t.model_dump(),
        "patient_alias": patient_alias,
        "turn_ready": turn_ready,
        "centroid_shifted": centroid_shifted,
        "before_snapshot": before_snap,
        "status": status,
        "alert_raised_at": alert_raised_at,
        "calibrated": bool(dev_row["calibrated_at"]),
        "calibrated_at": dev_row["calibrated_at"],
        "consent_recorded": consent_recorded,
    }
    await broadcast_state()
    return {"ok": True, "turn_ready": turn_ready, "status": status}


@app.post("/turns/confirm")
async def confirm_turn(req: ConfirmTurnReq):
    ensure_db()
    b = beds.get(req.bed_id)
    if not b:
        raise HTTPException(status_code=404, detail="Bed not found")
    if not b.get("turn_ready"):
        raise HTTPException(status_code=400, detail="Sensor has not confirmed >=15 min sacrum decompression + centroid shift yet")

    before_snap = b.get("before_snapshot") or {
        "grid_16x8": b["grid_16x8"], "centroid_x": 0.5, "centroid_y": 0.5, "pose": "supine", "sacrum_loaded_sec": 7500
    }
    after_snap = {
        "grid_16x8": b["grid_16x8"],
        "centroid_x": b["centroid_x"],
        "centroid_y": b["centroid_y"],
        "pose": b["inferred_pose"],
        "sacrum_unloaded_sec": b["sacrum_unloaded_sec"],
        "timestamp": b["timestamp"],
    }

    conn = get_conn()
    last_row = conn.execute("SELECT entry_hash FROM turn_ledger ORDER BY id DESC LIMIT 1").fetchone()
    count_row = conn.execute("SELECT COUNT(*) FROM turn_ledger").fetchone()
    prev_hash = last_row["entry_hash"] if last_row else "GENESIS"
    ts = datetime.now(timezone.utc).isoformat()
    bef_str = json.dumps(before_snap)
    aft_str = json.dumps(after_snap)
    entry_hash = compute_entry_hash(
        req.bed_id, b["patient_alias"], "TURN_CONFIRMED", ts, req.nurse_id,
        b["sacrum_unloaded_sec"], bef_str, aft_str, prev_hash
    )

    alert_to_turn_sec = None
    alert_ts = b.get("alert_raised_at")
    if alert_ts:
        try:
            dt_alert = datetime.fromisoformat(alert_ts)
            dt_now = datetime.fromisoformat(ts)
            alert_to_turn_sec = max(0.0, (dt_now - dt_alert).total_seconds())
        except Exception:
            alert_to_turn_sec = None

    conn.execute(
        """
        INSERT INTO turn_ledger (
            bed_id, patient_alias, event_type, timestamp, nurse_id,
            sacrum_unloaded_sec, before_snapshot, after_snapshot,
            prev_hash, entry_hash, alert_to_turn_sec
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            req.bed_id, b["patient_alias"], "TURN_CONFIRMED", ts, req.nurse_id,
            b["sacrum_unloaded_sec"], bef_str, aft_str, prev_hash, entry_hash, alert_to_turn_sec
        ),
    )
    conn.execute(
        "UPDATE dose_state SET alert_raised_at = NULL, status = 'SAFE', updated_at = ? WHERE bed_id = ?",
        (ts, req.bed_id),
    )
    conn.commit()
    conn.close()

    push_witness(entry_hash, (count_row[0] if count_row else 0) + 1, ts)
    b["turn_ready"] = False
    b["alert_raised_at"] = None
    await broadcast_state()
    return {"ok": True, "entry_hash": entry_hash}


@app.post("/beds/{bed_id}/calibrate")
async def calibrate_bed(bed_id: str, req: Optional[CalibrateReq] = None):
    ensure_db()
    ts = datetime.now(timezone.utc).isoformat()
    b = beds.get(bed_id)
    if req and req.baseline_grid:
        baseline = req.baseline_grid
    elif b and b.get("grid_16x8"):
        baseline = b["grid_16x8"]
    else:
        baseline = [[0.04 for _ in range(8)] for _ in range(16)]

    conn = get_conn()
    dev = conn.execute("SELECT device_id FROM devices WHERE bed_id = ?", (bed_id,)).fetchone()
    if dev:
        conn.execute(
            "UPDATE devices SET baseline_grid_json = ?, calibrated_at = ? WHERE device_id = ?",
            (json.dumps(baseline), ts, dev["device_id"]),
        )
    else:
        conn.execute(
            "INSERT INTO devices (device_id, bed_id, last_counter, baseline_grid_json, calibrated_at) VALUES (?, ?, -1, ?, ?)",
            (f"dev-{bed_id}", bed_id, json.dumps(baseline), ts),
        )
    conn.commit()
    conn.close()

    if b:
        b["calibrated"] = True
        b["calibrated_at"] = ts

    await broadcast_state()
    return {"ok": True, "bed_id": bed_id, "calibrated": True, "calibrated_at": ts}


@app.post("/beds/{bed_id}/assign")
async def assign_bed(bed_id: str, req: AssignBedReq):
    ensure_db()
    ts = datetime.now(timezone.utc).isoformat()
    consent_at = ts if req.consent_recorded else None

    conn = get_conn()
    conn.execute(
        """
        INSERT INTO ward_assignments (bed_id, pseudonymous_id, consent_recorded, consent_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(bed_id) DO UPDATE SET
            pseudonymous_id = excluded.pseudonymous_id,
            consent_recorded = excluded.consent_recorded,
            consent_at = excluded.consent_at
        """,
        (bed_id, req.pseudonymous_id, 1 if req.consent_recorded else 0, consent_at),
    )
    conn.commit()
    conn.close()

    if bed_id in beds:
        beds[bed_id]["patient_alias"] = req.pseudonymous_id
        beds[bed_id]["consent_recorded"] = req.consent_recorded

    await broadcast_state()
    return {
        "ok": True,
        "bed_id": bed_id,
        "pseudonymous_id": req.pseudonymous_id,
        "consent_recorded": req.consent_recorded,
        "consent_at": consent_at,
    }


@app.post("/config/thresholds")
async def update_thresholds(req: ThresholdsReq):
    ensure_db()
    ts = datetime.now(timezone.utc).isoformat()
    conn = get_conn()
    updates = {}
    if req.turn_interval_sec is not None:
        updates["turn_interval_sec"] = str(req.turn_interval_sec)
    if req.relief_required_sec is not None:
        updates["relief_required_sec"] = str(req.relief_required_sec)
    if req.centroid_shift_min is not None:
        updates["centroid_shift_min"] = str(req.centroid_shift_min)

    for k, v in updates.items():
        conn.execute(
            """
            INSERT INTO hospital_config (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (k, v, ts),
        )
    conn.commit()
    conn.close()

    cfg = get_hospital_config()
    await broadcast_state()
    return {"ok": True, "config": cfg}


@app.get("/metrics/ward")
def get_ward_metrics():
    return compute_ward_metrics()


@app.get("/audit/export")
def export_audit_csv():
    ensure_db()
    audit = verify_chain()
    broken = set(audit["broken_ids"])

    conn = get_conn()
    rows = conn.execute(
        "SELECT id, bed_id, patient_alias, event_type, timestamp, nurse_id, sacrum_unloaded_sec, prev_hash, entry_hash FROM turn_ledger ORDER BY id ASC"
    ).fetchall()
    conn.close()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "id", "bed_id", "patient_alias", "event_type", "timestamp",
        "nurse_id", "sacrum_unloaded_sec", "prev_hash", "entry_hash", "chain_status",
    ])
    for r in rows:
        row_status = "TAMPERED" if r["id"] in broken else "VALID"
        writer.writerow([
            r["id"], r["bed_id"], r["patient_alias"], r["event_type"], r["timestamp"],
            r["nurse_id"], r["sacrum_unloaded_sec"], r["prev_hash"], r["entry_hash"], row_status,
        ])

    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=turnwise_audit.csv"},
    )


@app.post("/demo/tamper")
async def tamper_latest_row():
    """Intentionally alter a DB row directly to demonstrate tamper-evident detection."""
    ensure_db()
    conn = get_conn()
    row = conn.execute("SELECT id FROM turn_ledger ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=400, detail="No ledger entries yet — confirm a turn first")
    # Temporarily drop append-only update trigger for live judge demo, then restore it
    conn.execute("DROP TRIGGER IF EXISTS prevent_turn_ledger_update")
    conn.execute("UPDATE turn_ledger SET nurse_id = 'nurse_backfilled_EDIT' WHERE id = ?", (row["id"],))
    _create_ledger_triggers(conn)
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(turn_ledger)").fetchall()]
    if "alert_to_turn_sec" not in cols:
        conn.execute("ALTER TABLE turn_ledger ADD COLUMN alert_to_turn_sec REAL")
    conn.commit()
    conn.close()
    await broadcast_state()
    return {"ok": True, "tampered_id": row["id"]}


@app.get("/state")
def get_state():
    return build_state_snapshot()


@app.get("/audit/verify")
def audit_verify():
    return verify_chain()


@app.post("/sim/command")
def queue_sim_command(cmd: SimCommandReq):
    if cmd.time_scale is not None:
        sim_control["time_scale"] = cmd.time_scale
    if cmd.action != "set_speed":
        sim_control["pending_commands"].append({"bed_id": cmd.bed_id, "action": cmd.action, "timer_sec": cmd.timer_sec})
    return {"ok": True}


@app.get("/sim/poll")
def poll_sim_commands():
    cmds = list(sim_control["pending_commands"])
    sim_control["pending_commands"].clear()
    return {"time_scale": sim_control["time_scale"], "commands": cmds}


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    clients.add(ws)
    try:
        await ws.send_text(json.dumps(build_state_snapshot()))
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        clients.discard(ws)


if __name__ == "__main__":
    init_db()
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
