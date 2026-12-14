"""TurnWise 6-Bed Hardware Simulator: emits 1s HMAC-signed 16x8 pressure summaries."""
import hashlib
import hmac
import json
import math
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://127.0.0.1:8000")
DEVICE_SECRET = b"turnwise-mvp-shared-key-2026"
ROW_NORMALIZED = tuple(r / 15.0 for r in range(16))
COL_NORMALIZED = tuple(c / 7.0 for c in range(8))


def sign_packet(device_id: str, counter: int, timestamp: str) -> str:
    msg = f"{device_id}:{counter}:{timestamp}".encode("utf-8")
    return hmac.new(DEVICE_SECRET, msg, hashlib.sha256).hexdigest()


def make_grid(pose: str, jitter: float = 0.0):
    """Generate realistic 16x8 (row 0 head -> row 15 feet, col 0..7) relative load grid."""
    grid = [[0.04 for _ in range(8)] for _ in range(16)]
    if pose == "supine":
        col_center = 3.5 + jitter
        zones = [(3.0, col_center, 0.85, 1.3), (7.5, col_center, 0.96, 1.5), (13.5, col_center, 0.82, 1.1)]
    elif pose == "left_lateral":
        col_center = 1.6 + jitter
        zones = [(3.5, col_center, 0.72, 1.2), (7.5, col_center, 0.92, 1.4), (12.5, col_center + 0.2, 0.65, 1.1)]
    else:  # right_lateral
        col_center = 5.4 + jitter
        zones = [(3.5, col_center, 0.72, 1.2), (7.5, col_center, 0.92, 1.4), (12.5, col_center - 0.2, 0.65, 1.1)]

    total_w = 0.0
    cx_sum = 0.0
    cy_sum = 0.0
    for r in range(16):
        for c in range(8):
            val = 0.05
            for zr, zc, amp, rad in zones:
                d2 = ((r - zr) ** 2) / (rad * 1.4) + ((c - zc) ** 2) / rad
                val += amp * math.exp(-d2)
            val = round(min(1.0, max(0.0, val)), 3)
            grid[r][c] = val
            if val > 0.15:
                total_w += val
                cx_sum += val * COL_NORMALIZED[c]
                cy_sum += val * ROW_NORMALIZED[r]

    cx = round(cx_sum / total_w, 3) if total_w > 0 else 0.5
    cy = round(cy_sum / total_w, 3) if total_w > 0 else 0.5
    return grid, cx, cy


# Initial 6-bed ward state with per-bed countdown timers (equal 30s default interval, staggered start)
ward = {
    "Ward_A_Bed_01": {"alias": "Patient A-01 (Stroke)", "dev": "esp32-bed-01", "pose": "supine", "loaded": 2100, "unloaded": 0, "counter": 100, "nudge_timer": 0, "offline_buf": [], "offline_left": 0, "timer_interval": 30, "timer_rem": 25, "visit_ticks": 0},
    "Ward_A_Bed_02": {"alias": "Patient A-02 (ICU)", "dev": "esp32-bed-02", "pose": "left_lateral", "loaded": 0, "unloaded": 1020, "counter": 100, "nudge_timer": 0, "offline_buf": [], "offline_left": 0, "timer_interval": 30, "timer_rem": 18, "visit_ticks": 0},
    "Ward_A_Bed_03": {"alias": "Patient A-03 (Spinal)", "dev": "esp32-bed-03", "pose": "supine", "loaded": 7500, "unloaded": 0, "counter": 100, "nudge_timer": 0, "offline_buf": [], "offline_left": 0, "timer_interval": 30, "timer_rem": 8, "visit_ticks": 0},
    "Ward_A_Bed_04": {"alias": "Patient A-04 (Neuro)", "dev": "esp32-bed-04", "pose": "supine", "loaded": 5800, "unloaded": 0, "counter": 100, "nudge_timer": 0, "offline_buf": [], "offline_left": 0, "timer_interval": 30, "timer_rem": 14, "visit_ticks": 0},
    "Ward_A_Bed_05": {"alias": "Patient A-05 (Ortho)", "dev": "esp32-bed-05", "pose": "right_lateral", "loaded": 0, "unloaded": 540, "counter": 100, "nudge_timer": 0, "offline_buf": [], "offline_left": 0, "timer_interval": 30, "timer_rem": 22, "visit_ticks": 0},
    "Ward_A_Bed_06": {"alias": "Patient A-06 (Elderly)", "dev": "esp32-bed-06", "pose": "supine", "loaded": 3900, "unloaded": 0, "counter": 100, "nudge_timer": 0, "offline_buf": [], "offline_left": 0, "timer_interval": 30, "timer_rem": 30, "visit_ticks": 0},
}


def post_json(path: str, payload: dict):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(GATEWAY_URL + path, data=data, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return None


def sync_initial_counters():
    """Sync each simulated bed's counter above the DB's persisted last_counter so restarts never trigger 409."""
    try:
        with urllib.request.urlopen(GATEWAY_URL + "/state", timeout=2.0) as resp:
            st = json.loads(resp.read().decode("utf-8"))
            for bid, bdata in st.get("beds", {}).items():
                if bid in ward:
                    ward[bid]["counter"] = max(ward[bid]["counter"], int(bdata.get("counter", 0)) + 1)
                    ward[bid]["pose"] = bdata.get("inferred_pose", ward[bid]["pose"])
                    ward[bid]["loaded"] = int(bdata.get("sacrum_loaded_sec", ward[bid]["loaded"]))
                    ward[bid]["unloaded"] = int(bdata.get("sacrum_unloaded_sec", ward[bid]["unloaded"]))
    except Exception:
        pass


def main():
    print("TurnWise 6-Bed Simulator running ->", GATEWAY_URL)
    sync_initial_counters()
    tick = 0
    while True:
        # Poll gateway for demo scenario commands
        time_scale = 60
        try:
            with urllib.request.urlopen(GATEWAY_URL + "/sim/poll", timeout=1.0) as resp:
                ctl = json.loads(resp.read().decode("utf-8"))
                time_scale = ctl.get("time_scale", 60)
                for cmd in ctl.get("commands", []):
                    bid = cmd["bed_id"]
                    act = cmd["action"]
                    if act == "set_all_timers":
                        t_sec = max(5, int(cmd.get("timer_sec") or 30))
                        for idx_w, wb in enumerate(ward.values()):
                            wb["timer_interval"] = t_sec
                            wb["timer_rem"] = max(3, t_sec - idx_w * 3) if t_sec > 15 else t_sec
                        continue
                    if bid not in ward:
                        continue
                    b = ward[bid]
                    if act == "set_timer":
                        t_sec = max(3, int(cmd.get("timer_sec") or 30))
                        b["timer_interval"] = t_sec
                        b["timer_rem"] = t_sec
                    elif act == "valid_turn":
                        b["visit_ticks"] = 6
                        b["timer_rem"] = b["timer_interval"]
                        b["nudge_timer"] = 0
                    elif act == "fake_nudge":
                        b["pose"] = "left_lateral"
                        b["nudge_timer"] = 5  # slides back after 5 real ticks (<15m relief)
                    elif act == "offline_cut":
                        b["offline_left"] = 12  # buffer 12 ticks locally, then burst
                    elif act == "reset_overdue":
                        b["pose"] = "supine"
                        b["loaded"] = 7500
                        b["unloaded"] = 0
                        b["visit_ticks"] = 0
                    elif act == "replay_attack":
                        ts = datetime.now(timezone.utc).isoformat()
                        stale = max(1, b["counter"] - 3)
                        grid, cx, cy = make_grid(b["pose"])
                        pkt = {
                            "bed_id": bid, "patient_alias": b["alias"], "device_id": b["dev"],
                            "counter": stale, "timestamp": ts, "signature": sign_packet(b["dev"], stale, ts),
                            "grid_16x8": grid, "centroid_x": cx, "centroid_y": cy,
                            "inferred_pose": b["pose"], "sacrum_loaded_sec": b["loaded"],
                            "sacrum_unloaded_sec": b["unloaded"], "moisture_sacrum": 0.18,
                            "temp_sacrum": 36.8, "temp_heels": 35.4,
                        }
                        post_json("/ingest", pkt)
        except Exception:
            pass

        dt_sim = time_scale  # simulated seconds per 1 real-time tick
        for bid, b in ward.items():
            if b["nudge_timer"] > 0:
                b["nudge_timer"] -= 1
                if b["nudge_timer"] == 0:
                    # Silent slide back to supine before 15 min!
                    b["pose"] = "supine"
                    b["unloaded"] = 0
                    b["loaded"] = max(b["loaded"], 7200)

            if b["visit_ticks"] > 0:
                b["visit_ticks"] -= 1
                if b["visit_ticks"] == 3:
                    # Nurse arrived bedside -> turn patient to next sleep posture
                    b["pose"] = "left_lateral" if b["pose"] == "supine" else ("right_lateral" if b["pose"] == "left_lateral" else "supine")
                    if b["pose"] == "supine":
                        b["loaded"] = 0
                        b["unloaded"] = 0
                    else:
                        b["loaded"] = 0
                        b["unloaded"] = 960  # mark decompressed & ready for sign-off
            else:
                b["timer_rem"] -= 1
                if b["timer_rem"] <= 0:
                    b["visit_ticks"] = 6  # Nurse walks to bed, stands beside it, turns patient, then returns
                    b["timer_rem"] = b["timer_interval"]

            if b["pose"] == "supine":
                b["loaded"] += dt_sim
                b["unloaded"] = 0
            else:
                b["unloaded"] += dt_sim

            b["counter"] += 1
            ts = datetime.now(timezone.utc).isoformat()
            jitter = 0.08 * math.sin(tick * 0.4 + hash(bid) % 5)
            grid, cx, cy = make_grid(b["pose"], jitter)
            pkt = {
                "bed_id": bid,
                "patient_alias": b["alias"],
                "device_id": b["dev"],
                "counter": b["counter"],
                "timestamp": ts,
                "signature": sign_packet(b["dev"], b["counter"], ts),
                "grid_16x8": grid,
                "centroid_x": cx,
                "centroid_y": cy,
                "inferred_pose": b["pose"],
                "sacrum_loaded_sec": b["loaded"],
                "sacrum_unloaded_sec": b["unloaded"],
                "moisture_sacrum": round(0.15 + (0.25 if b["loaded"] > 6000 else 0.0), 2),
                "temp_sacrum": round(36.5 + (0.6 if b["loaded"] > 6000 else 0.0), 1),
                "temp_heels": 35.3,
                "buffered": False,
                "timer_remaining_sec": b["timer_rem"],
                "timer_interval_sec": b["timer_interval"],
                "nurse_visiting": b["visit_ticks"] > 0,
            }

            if b["offline_left"] > 0:
                b["offline_left"] -= 1
                pkt["buffered"] = True
                b["offline_buf"].append(pkt)
                continue

            if b["offline_buf"]:
                for old_pkt in b["offline_buf"]:
                    post_json("/ingest", old_pkt)
                b["offline_buf"].clear()

            post_json("/ingest", pkt)

        tick += 1
        time.sleep(1.0)


if __name__ == "__main__":
    main()
