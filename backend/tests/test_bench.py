"""Verification test suite for TurnWise Ward Gateway & Witness Server."""
import csv
import hashlib
import hmac
import io
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import server  # noqa: E402
import witness  # noqa: E402


def make_signature(device_id: str, counter: int, timestamp: str) -> str:
    msg = f"{device_id}:{counter}:{timestamp}".encode("utf-8")
    return hmac.new(server.DEVICE_SECRET, msg, hashlib.sha256).hexdigest()


def make_grid(val: float = 0.25) -> list[list[float]]:
    return [[val for _ in range(8)] for _ in range(16)]


def make_telemetry(
    bed_id: str = "Ward_A_Bed_01",
    device_id: str = "esp32-bed-01",
    counter: int = 1,
    centroid_x: float = 0.50,
    inferred_pose: str = "supine",
    sacrum_loaded_sec: int = 0,
    sacrum_unloaded_sec: int = 0,
    buffered: bool = False,
    timestamp: str | None = None,
    signature: str | None = None,
) -> dict:
    ts = timestamp or datetime.now(timezone.utc).isoformat()
    sig = signature if signature is not None else make_signature(device_id, counter, ts)
    return {
        "bed_id": bed_id,
        "patient_alias": "Patient A-01",
        "device_id": device_id,
        "counter": counter,
        "timestamp": ts,
        "signature": sig,
        "grid_16x8": make_grid(0.35 if inferred_pose == "supine" else 0.12),
        "centroid_x": centroid_x,
        "centroid_y": 0.50,
        "inferred_pose": inferred_pose,
        "sacrum_loaded_sec": sacrum_loaded_sec,
        "sacrum_unloaded_sec": sacrum_unloaded_sec,
        "moisture_sacrum": 0.22,
        "temp_sacrum": 36.4,
        "temp_heels": 35.1,
        "buffered": buffered,
    }


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    """Provide an isolated TestClient backed by temporary SQLite databases."""
    db_file = str(tmp_path / "test_turnwise.db")
    witness_file = str(tmp_path / "test_witness.db")

    monkeypatch.setenv("TURNWISE_DB_PATH", db_file)
    monkeypatch.setenv("WITNESS_DB_PATH", witness_file)
    monkeypatch.setattr(server, "DB_PATH", db_file)
    monkeypatch.setattr(witness, "WITNESS_DB_PATH", witness_file)

    server.beds.clear()
    server.last_counters.clear()
    server.security_events.clear()
    server.sim_control["pending_commands"].clear()
    server._initialized_db_path = None
    server.init_db()
    witness.init_db(witness_file)

    witness_client = TestClient(witness.app)

    def _push_witness(chain_head: str, count: int, ts: str):
        witness_client.post(
            "/head",
            json={"chain_head": chain_head, "entry_count": count, "updated_at": ts},
        )

    def _fetch_witness() -> dict:
        return witness_client.get("/head").json()

    monkeypatch.setattr(server, "push_witness", _push_witness)
    monkeypatch.setattr(server, "fetch_witness", _fetch_witness)

    with TestClient(server.app) as client:
        yield client, db_file, witness_file


def test_50_valid_turns_vs_50_fake_nudges(isolated_env):
    client, _, _ = isolated_env
    beds_and_devices = [
        ("Ward_A_Bed_01", "esp32-bed-01"),
        ("Ward_A_Bed_02", "esp32-bed-02"),
        ("Ward_A_Bed_03", "esp32-bed-03"),
        ("Ward_A_Bed_04", "esp32-bed-04"),
        ("Ward_A_Bed_05", "esp32-bed-05"),
        ("Ward_A_Bed_06", "esp32-bed-06"),
    ]
    counters = {dev: 1 for _, dev in beds_and_devices}

    # 50 valid turns: supine load -> centroid shift >= 0.14 + sacrum_unloaded_sec >= 900
    for i in range(50):
        bed_id, dev_id = beds_and_devices[i % len(beds_and_devices)]
        c1 = counters[dev_id]
        counters[dev_id] += 1
        r_load = client.post(
            "/ingest",
            json=make_telemetry(
                bed_id=bed_id,
                device_id=dev_id,
                counter=c1,
                centroid_x=0.50,
                inferred_pose="supine",
                sacrum_loaded_sec=7500,
                sacrum_unloaded_sec=0,
            ),
        )
        assert r_load.status_code == 200
        assert r_load.json()["turn_ready"] is False

        c2 = counters[dev_id]
        counters[dev_id] += 1
        r_turn = client.post(
            "/ingest",
            json=make_telemetry(
                bed_id=bed_id,
                device_id=dev_id,
                counter=c2,
                centroid_x=0.72,  # |0.72 - 0.50| = 0.22 >= 0.14
                inferred_pose="right_lateral",
                sacrum_loaded_sec=0,
                sacrum_unloaded_sec=900,
            ),
        )
        assert r_turn.status_code == 200
        assert r_turn.json()["turn_ready"] is True

        r_conf = client.post(
            "/turns/confirm",
            json={"bed_id": bed_id, "nurse_id": f"nurse_{(i % 4) + 1}"},
        )
        assert r_conf.status_code == 200
        assert r_conf.json()["ok"] is True

    # 50 fake nudges: 25 brief nudges (relief < 900s), 25 insufficient centroid shift (< 0.14)
    for i in range(50):
        bed_id, dev_id = beds_and_devices[i % len(beds_and_devices)]
        c = counters[dev_id]
        counters[dev_id] += 1
        if i < 25:
            payload = make_telemetry(
                bed_id=bed_id,
                device_id=dev_id,
                counter=c,
                centroid_x=0.72,
                inferred_pose="right_lateral",
                sacrum_loaded_sec=0,
                sacrum_unloaded_sec=120,  # too brief
            )
        else:
            payload = make_telemetry(
                bed_id=bed_id,
                device_id=dev_id,
                counter=c,
                centroid_x=0.55,  # |0.55 - 0.50| = 0.05 < 0.14
                inferred_pose="supine",
                sacrum_loaded_sec=0,
                sacrum_unloaded_sec=950,
            )
        r_nudge = client.post("/ingest", json=payload)
        assert r_nudge.status_code == 200
        assert r_nudge.json()["turn_ready"] is False

        r_fail = client.post(
            "/turns/confirm",
            json={"bed_id": bed_id, "nurse_id": "nurse_nudge_test"},
        )
        assert r_fail.status_code == 400

    audit = client.get("/audit/verify").json()
    assert audit["valid"] is True
    assert audit["total_entries"] == 50
    assert audit["witness_match"] is True


def test_calibration_assignment_and_thresholds(isolated_env):
    client, _, _ = isolated_env

    # 1. Calibrate bed
    r_cal = client.post("/beds/Ward_A_Bed_01/calibrate", json={"baseline_grid": make_grid(0.03)})
    assert r_cal.status_code == 200
    cal_data = r_cal.json()
    assert cal_data["ok"] is True
    assert cal_data["bed_id"] == "Ward_A_Bed_01"
    assert cal_data["calibrated"] is True
    assert cal_data["calibrated_at"] is not None

    # 2. Pseudonymous assignment + DPDP consent
    r_assign = client.post(
        "/beds/Ward_A_Bed_01/assign",
        json={"pseudonymous_id": "DPDP-ANON-901", "consent_recorded": True},
    )
    assert r_assign.status_code == 200
    assign_data = r_assign.json()
    assert assign_data["ok"] is True
    assert assign_data["pseudonymous_id"] == "DPDP-ANON-901"
    assert assign_data["consent_recorded"] is True
    assert assign_data["consent_at"] is not None

    # Revoke consent check
    r_revoke = client.post(
        "/beds/Ward_A_Bed_02/assign",
        json={"pseudonymous_id": "DPDP-ANON-902", "consent_recorded": False},
    )
    assert r_revoke.status_code == 200
    assert r_revoke.json()["consent_recorded"] is False
    assert r_revoke.json()["consent_at"] is None

    # 3. Configurable thresholds
    r_cfg = client.post(
        "/config/thresholds",
        json={"turn_interval_sec": 3600, "relief_required_sec": 300, "centroid_shift_min": 0.12},
    )
    assert r_cfg.status_code == 200
    cfg = r_cfg.json()["config"]
    assert cfg["turn_interval_sec"] == 3600
    assert cfg["relief_required_sec"] == 300
    assert cfg["centroid_shift_min"] == pytest.approx(0.12)

    state = client.get("/state").json()
    assert state["assignments"]["Ward_A_Bed_01"]["pseudonymous_id"] == "DPDP-ANON-901"
    assert state["hospital_config"]["relief_required_sec"] == 300

    # Verify new relief threshold (300s) allows turn_ready=True
    r_turn = client.post(
        "/ingest",
        json=make_telemetry(
            bed_id="Ward_A_Bed_01",
            device_id="esp32-bed-01",
            counter=1,
            centroid_x=0.65,  # |0.65 - 0.50| = 0.15 >= 0.12
            inferred_pose="left_lateral",
            sacrum_loaded_sec=0,
            sacrum_unloaded_sec=300,
        ),
    )
    assert r_turn.status_code == 200
    assert r_turn.json()["turn_ready"] is True


def test_security_replay_signature_tamper_and_triggers(isolated_env):
    client, db_file, _ = isolated_env

    # Valid packet counter=1
    r_ok = client.post(
        "/ingest",
        json=make_telemetry(
            bed_id="Ward_A_Bed_01",
            device_id="esp32-bed-01",
            counter=1,
            centroid_x=0.75,
            inferred_pose="right_lateral",
            sacrum_unloaded_sec=950,
        ),
    )
    assert r_ok.status_code == 200

    # Replay counter=1 -> 409
    r_replay = client.post(
        "/ingest",
        json=make_telemetry(
            bed_id="Ward_A_Bed_01",
            device_id="esp32-bed-01",
            counter=1,
        ),
    )
    assert r_replay.status_code == 409

    # Invalid signature -> 401
    r_bad_sig = client.post(
        "/ingest",
        json=make_telemetry(
            bed_id="Ward_A_Bed_01",
            device_id="esp32-bed-01",
            counter=2,
            signature="deadbeef" * 8,
        ),
    )
    assert r_bad_sig.status_code == 401

    # Unregistered device -> 403
    r_unreg = client.post(
        "/ingest",
        json=make_telemetry(
            bed_id="Ward_A_Bed_01",
            device_id="esp32-rogue-99",
            counter=1,
        ),
    )
    assert r_unreg.status_code == 403

    # Confirm a turn so turn_ledger has a row
    r_conf = client.post("/turns/confirm", json={"bed_id": "Ward_A_Bed_01", "nurse_id": "nurse_ananya"})
    assert r_conf.status_code == 200
    assert client.get("/audit/verify").json()["valid"] is True

    # SQLite append-only trigger blocks direct UPDATE and DELETE
    conn = sqlite3.connect(db_file)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("UPDATE turn_ledger SET nurse_id = 'attacker' WHERE id = 1")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("DELETE FROM turn_ledger WHERE id = 1")
    conn.close()

    # /demo/tamper breaks GET /audit/verify
    r_tamper = client.post("/demo/tamper")
    assert r_tamper.status_code == 200
    tampered_id = r_tamper.json()["tampered_id"]

    verify_after = client.get("/audit/verify").json()
    assert verify_after["valid"] is False
    assert tampered_id in verify_after["broken_ids"]


def test_offline_burst_metrics_and_csv_export(isolated_env):
    client, _, _ = isolated_env
    base_ts = datetime.now(timezone.utc) - timedelta(minutes=20)

    # Offline burst: 10 buffered=True packets in monotonic counter order
    for c in range(1, 11):
        ts = (base_ts + timedelta(seconds=c * 60)).isoformat()
        payload = make_telemetry(
            bed_id="Ward_A_Bed_03",
            device_id="esp32-bed-03",
            counter=c,
            centroid_x=0.50 if c < 10 else 0.75,
            inferred_pose="supine" if c < 10 else "right_lateral",
            sacrum_loaded_sec=7300 if c < 10 else 0,
            sacrum_unloaded_sec=0 if c < 10 else 950,
            buffered=True,
            timestamp=ts,
        )
        r = client.post("/ingest", json=payload)
        assert r.status_code == 200

    # Confirm the turn after buffered burst
    r_conf = client.post("/turns/confirm", json={"bed_id": "Ward_A_Bed_03", "nurse_id": "nurse_burst"})
    assert r_conf.status_code == 200

    # GET /metrics/ward
    r_metrics = client.get("/metrics/ward")
    assert r_metrics.status_code == 200
    metrics = r_metrics.json()
    assert metrics["buffered_packets_synced"] == 10
    assert metrics["total_turns_confirmed"] >= 1
    assert "turn_compliance_pct" in metrics
    assert "avg_alert_to_turn_min" in metrics
    assert "alerts_per_patient_day" in metrics
    assert "rejected_packets_count" in metrics

    # GET /audit/export (CSV)
    r_csv = client.get("/audit/export")
    assert r_csv.status_code == 200
    assert "attachment; filename=turnwise_audit.csv" in r_csv.headers.get("content-disposition", "")
    assert "text/csv" in r_csv.headers.get("content-type", "")

    rows = list(csv.DictReader(io.StringIO(r_csv.text)))
    assert len(rows) == 1
    assert rows[0]["bed_id"] == "Ward_A_Bed_03"
    assert rows[0]["nurse_id"] == "nurse_burst"
    assert rows[0]["chain_status"] == "VALID"


def test_sleep_history_is_limited_per_bed_and_newest_first(isolated_env):
    _, db_file, _ = isolated_env
    conn = sqlite3.connect(db_file)
    for index in range(8):
        conn.execute(
            """
            INSERT INTO bed_sleep_history (
                bed_id, pose, grid_json, centroid_x, centroid_y, moisture_sacrum,
                temp_sacrum, duration_sec, clinical_note, timestamp
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "Ward_A_Bed_01", "supine", json.dumps(make_grid()), 0.5, 0.5,
                0.2, 36.5, 60, str(index), str(index),
            ),
        )
    conn.commit()
    conn.close()

    history = server._get_sleep_history(limit_per_bed=3)["Ward_A_Bed_01"]

    assert [row["clinical_note"] for row in history] == ["7", "6", "5"]
