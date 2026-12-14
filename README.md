# TurnWise

TurnWise is a prototype 3D ward digital twin for pressure-injury prevention. It combines a simulated or physical `16 x 8` under-sheet pressure mat, a FastAPI dose engine, a React Three Fiber ward view, and a tamper-evident care ledger.

The system ranks beds by turn urgency, checks whether an actual pressure-relieving reposition has occurred, and records confirmed turns in a SHA-256 hash-chained SQLite ledger that is cross-checked by a separate witness service.

> TurnWise is a nursing workflow and research prototype. It does not diagnose pressure injuries and does not replace clinical judgment.

## Key Capabilities

- **Pressure-aware turn queue:** Prioritizes beds as `OVERDUE`, `DUE_SOON`, `TURN_READY`, or `SAFE`.
- **Two-condition turn verification:** Requires both a centroid shift and sustained sacral decompression.
- **3D ward visualization:** Displays six beds, nurse and patient avatars, live pressure grids, and ward status.
- **Thermal-sheet history:** Replays posture and `16 x 8` pressure snapshots as a 3D thermal view.
- **Tamper-evident audit ledger:** Chains turn records with SHA-256 and records the chain head at an independent witness.
- **Packet integrity controls:** HMAC signatures, device registration, monotonic counters, and replay rejection.
- **Privacy-conscious demo data:** Uses pseudonymous patient identifiers and stores no real patient names.

## Technology Stack

| Layer | Technology |
|---|---|
| Ward gateway | Python, FastAPI, Uvicorn |
| Pressure ledger | SQLite |
| Independent witness | Python, FastAPI, SQLite |
| Telemetry demo | Python hardware simulator |
| Frontend | React, Vite, Tailwind CSS |
| 3D ward | React Three Fiber, Three.js, Drei |

---

## 1. The Problem & Quantified Pain Points

Bedridden patients (stroke, spinal injury, orthopaedic, ICU, frail elderly) develop largely preventable pressure injuries (bedsores) when two-hourly turns are missed or fail silently:

| Pain Point | Clinical & Industry Reality | Impact on Patients & Hospitals |
|---|---|---|
| **Missed Turns & Severe Staffing Gaps** | INC recommends `1:6` in general wards (`1:1` ICU), yet a Chhattisgarh CAG audit found ratios up to `1:20` in ICUs and `1:39` in non-ICU wards with `31%` nurse posts vacant. In an Indian multicentre ICU study, two-hourly turn compliance was only **24.36%** without alerts. | Nurses have no live queue showing which bed is most overdue. |
| **Late Detection in India** | Indian studies report **4.94%–7.8%** hospital prevalence (**22.8%** in govt orthopaedic wards; **40.9%** in long-stay neurology), with **42.8%** of North India tertiary cases already at **Grade III** when detected. | Injuries are caught after deep tissue damage has already occurred. |
| **Silent Turn Failures** | Even when a turn happens, a patient can slide back or pillows/wedges flatten, returning pressure to the sacrum unnoticed. | Brief nudges or angle-only wearables clear alerts without true tissue decompression. |
| **Unverifiable Handwritten Records** | Paper turn charts are filled by hand later and lack tamper-evidence. In recent Indian consumer commission rulings (`₹15.5 lakh` Punjab liability award, Nov 2026; `₹5 lakh` NCDRC reversal, Oct 2025), outcomes hinged on what records could prove. | Neither families nor hospitals have trustworthy evidence during NABH audits or legal disputes. |
| **Upcoming Privacy Mandates** | India's DPDP Rules (notified 13 Nov 2025; substantive security & breach duties effective **13 May 2027**) require privacy-by-design in new patient-data systems. | Camera/audio monitoring or exposed PII creates compliance liability. |

---

## 2. Proposed Solution

TurnWise enforces four architectural guarantees end-to-end:

1. **Direct `16 × 8` Relative-Load Pressure Sensing (`sim_beds.py` / ESP32 Bed Node)**
   - Tracks `16 × 8` normalized channel loads (`row 0 head → row 15 feet`, `col 0 → 7`), load centroid `(centroid_x, centroid_y)`, sacral resistive moisture, and sacrum/heel temperature.
   - Uses **per-bed calibrated relative baselines** (`POST /beds/{bed_id}/calibrate`) rather than absolute `mm Hg` claims, avoiding Velostat thermal/hysteresis drift.
2. **Two-Condition Turn Verification & Turn-Next Queue (`server.py`)**
   - Ranks every bed in real time (`OVERDUE` → `DUE_SOON` → `TURN_READY` → `SAFE`) by sacral pressure-time dose.
   - Marks a turn valid only when **both** conditions hold:
     - **Centroid shift** (`|centroid_x - 0.5| >= 0.14`), and
     - **Sustained sacral decompression** (`sacrum_unloaded_sec >= 900s` / `15 min` default, configurable via `POST /config/thresholds`).
   - Blocks small nudges or quick slide-backs from clearing an overdue alert.
3. **Tamper-Evident Hash-Chained Ledger + Independent Witness (`server.py` + `witness.py`)**
   - Confirmed turns hash `(bed_id, patient_alias, event_type, timestamp, nurse_id, sacrum_unloaded_sec, before_snapshot, after_snapshot, prev_hash)` using **SHA-256** and write to an append-only SQLite `turn_ledger` protected by `BEFORE UPDATE` and `BEFORE DELETE` `ABORT` triggers.
   - Periodic `chain_head` hashes are pushed to an independent Witness server (`witness.py` on `:8001`, persisted in `witness.db`). `GET /audit/verify` cross-checks every row and the Witness head to detect manual DB tampering.
4. **Interactive 3D Ward Digital Twin & 3D Thermal Sheet History (`frontend/`)**
   - Full-viewport **React Three Fiber** 3D ward (`Ward_A_Bed_01`–`Ward_A_Bed_06`) with articulated 3D patient avatars that physically roll between `supine`, `left_lateral`, and `right_lateral`, a walking 3D nurse avatar (`Nurse Ananya`), live `16 × 8` mattress heatmaps, per-bed repositioning timers, and an interactive **3D Thermal Sheet Sleep History** viewer.

---

## 3. System Architecture & Design

### End-to-End Pipeline

```mermaid
flowchart LR
    A["1. Bed Node (ESP32 / 16x8 Sim)"] -->|"Signed 1s JSON (HMAC + Counter)"| B["2. FastAPI Gateway (:8000)"]
    B --> C["Dose Engine & 2-Condition Validator"]
    C --> D["Turn-Next Queue & Ward KPIs"]
    C --> E["Append-Only Hash-Chained Ledger (turnwise.db)"]
    E -->|"Chain Head Hash"| F["Independent Witness Server (:8001 / witness.db)"]
    B -->|"WebSocket (/ws)"| G["3D Ward Digital Twin (React Three Fiber)"]
```

### Persistent Data Model (`turnwise.db` + `witness.db`)

| Table | Purpose |
|---|---|
| `devices` | Registered bed device IDs, persisted `last_counter` (replay protection), `baseline_grid_json`, `calibrated_at`. |
| `ward_assignments` | Bed-to-pseudonymous patient ID mapping + DPDP `consent_recorded` & `consent_at` (no real patient names stored). |
| `dose_state` | Persisted per-bed `sacrum_loaded_sec`, `sacrum_unloaded_sec`, `current_pose`, `alert_raised_at`, `status`. |
| `telemetry_summaries` | Persisted 1-second telemetry summaries with `buffered` flag for offline sync tracking. |
| `turn_ledger` | Append-only SHA-256 hash-chained turn records with `before_snapshot`, `after_snapshot`, `alert_to_turn_sec`, and `BEFORE UPDATE`/`DELETE` `ABORT` triggers. |
| `security_audit_log` | Persisted security rejections (`INVALID_SIGNATURE`, `REPLAY_REJECTED`, `UNREGISTERED_DEVICE`). |
| `hospital_config` | Configurable ward protocol (`turn_interval_sec`, `relief_required_sec`, `centroid_shift_min`). |
| `bed_sleep_history` | Chronological posture & `16 × 8` thermal-sheet snapshots with clinical notes for 3D sleep history replay. |
| `witness_state` (`witness.db`) | Independent `chain_head`, `entry_count`, and `updated_at` stored outside the main ward database. |

### Core API Endpoints

- `POST /ingest` — Verifies device registration (`403`), HMAC-SHA256 signature (`401`), and monotonic counter (`409`); updates dose timers and broadcasts via WebSocket.
- `POST /turns/confirm` — Logs a sensor-verified turn into the hash chain and pushes the new head to the Witness server.
- `POST /beds/{bed_id}/calibrate` — Captures empty-bed baseline and marks the mat calibrated.
- `POST /beds/{bed_id}/assign` — Updates pseudonymous patient ID and DPDP consent status.
- `POST /config/thresholds` — Updates hospital turn interval and required decompression duration.
- `GET /metrics/ward` — Returns `turn_compliance_pct`, `avg_alert_to_turn_min`, `alerts_per_patient_day`, `buffered_packets_synced`, and `rejected_packets_count`.
- `GET /audit/verify` & `GET /audit/export` — Verifies the full SHA-256 chain against Witness and exports `turnwise_audit.csv`.
- `WS /ws` & `GET /state` — Real-time ward state stream for the 3D UI.

---

## 4. Clinical SaaS 3D Ward Interface

Designed with a minimalist clinical UI (`Tailwind CSS`, `Inter` typography, `tabular-nums`, frosted-glass floating panels over a `100vh` 3D viewport):

- **56px Top Command Bar**: Displays live **Compliance %**, **Avg Alert→Turn**, **Alerts/Pt**, **Protocol Settings** popover, **Export CSV**, **Ward Overview**, and the live **Chain Verified / TAMPER DETECTED** status pill.
- **Floating Left Turn-Next Queue (`280px`)**: Ranks beds by urgency with soft pastel status pills (`Overdue`, `Due Soon`, `Turn Ready`, `Safe`), loaded/relief durations, and live per-bed countdown timers.
- **Full-Bleed 3D Ward Viewport**: Interactive 6-bed clinical bay (`Ward_A_Bed_01`–`Ward_A_Bed_06`) with a central nurse station, walking nurse avatar (`Nurse Ananya`), articulated patient avatars, and live `16 × 8` pressure-mat heatmaps.
- **Floating Right Patient Inspector (`340px`)**:
  - **Turn Now** primary action + **Repositioning Timer** (`Set Bed Timer (s)`).
  - **Patient Info & Personalized Care** (age, diagnosis, preferred side, care plan) + **Clinical Status**.
  - **Bed Sensor & Privacy** (`Calibrate Mat Baseline`, pseudonymous ID, DPDP consent toggle).
  - **Before vs. After `16 × 8` Comparison** & **Sleep History · 3D Thermal Sheets** (interactive mini 3D thermal sheets + `View on 3D Bed` preview).
  - **Care Ledger** with audit integrity verification.
- **Collapsible `Ward Controls` Dock**: Bottom-center pill for triggering brief-shift checks, offline ring-buffer syncs, packet-integrity checks, equal ward intervals, and sampling speeds (`1x`, `60x`, `120x`).

---

## 5. Feasibility, Viability, Scalability & Sustainability

- **Feasibility**: Uses low-cost, off-the-shelf hardware (ESP32, Velostat sheet, copper tape, analog multiplexer, moisture/temp sensors) and explainable rule-based logic—no ML required for the MVP.
- **Viability**: Consumable under-sheet mats separate mechanical wear from reusable ESP32 electronics, targeting private NABH-accredited hospitals first and scaling down in cost for understaffed government wards.
- **Scalability**: 1-second zone summaries keep bandwidth minimal so one ward gateway serves an entire ward; offline ring buffering handles intermittent ward Wi-Fi.
- **Sustainability & Regulatory Note**: Automated `pytest` bench suite verifies turn specificity, security rejections, and CSV exports; clinical deployment requires confirming classification under India's **Medical Devices Rules, 2017** and **CDSCO** medical-device-software guidance.

---

## 6. Security & Privacy Architecture

- **Zero Cameras or Audio**: Only `16 × 8` relative-load summaries, centroid coordinates, and environmental scalars leave the bed.
- **DPDP-Aligned Pseudonymity**: Ward dashboards use pseudonymous IDs and record monitoring consent (`ward_assignments`); real patient identity remains in the hospital's own records system.
- **Device & Packet Integrity**: Per-device HMAC-SHA256 signing (`401` on bad signature), persistent monotonic counters (`409` on replay), and device registry checks (`403` on unknown devices).
- **Honest Limits**:
  - The hash chain is **tamper-evident** (reveals edits against the Witness server), not tamper-proof.
  - The prototype demonstrates firmware-level HMAC signing; production hardware adds secure boot and flash encryption.
  - Some pressure injuries remain clinically unavoidable even with optimal care; TurnWise reduces risk and proves care delivery.

---

## 7. Future Scope & Roadmap

- **Phase 0 (Bench — Current)**: Calibration, 50/50 real-vs-nudge turn specificity, tamper/replay rejection, and offline buffer tests.
- **Phase 1 (Ward Observation — Post-Ethics Approval)**: 2-week silent baseline monitoring with alerts off to compare sensor data against paper charts.
- **Phase 2 (Ward Intervention)**: Enable Turn-Next Queue and alerts to measure turn compliance, alert-to-turn latency, and alert burden.
- **Phase 3 (Scale & Home Care)**: Multi-ward hospital rollouts, HIS/NDHM care-record export, multilingual home-care kit (Tamil, Hindi, English), and optional learned risk scoring on top of the dose baseline.

---

## 8. Quick Start & Verification

### One-Command Startup (Windows)

```powershell
.\start-local.ps1 # or .\start_all.ps1 inside turnwise-prototype/
```

### Manual Startup

```powershell
# 1. Witness Server (:8001)
python backend/witness.py

# 2. FastAPI Ward Gateway (:8000)
python backend/server.py

# 3. 6-Bed 16x8 Hardware Simulator
python backend/sim_beds.py

# 4. 3D Ward Frontend (:5173)
cd frontend
npm install
npm run dev
```

Open **http://localhost:5173** in your browser.

### Verification Commands

```powershell
# Backend bench tests (50/50 turns, calibration, DPDP consent, replay/signature/tamper, CSV export)
pytest backend/tests/test_bench.py -v

# Frontend production build
cd frontend
npm run build
```

### Cloud Deployment Note (Vercel + Persistent Python Host)

- **Frontend (`frontend/`)**: Deployable directly on **Vercel** (`Root Directory: frontend`, `Build Command: npm run build`, `Output Directory: dist`). Set `VITE_API_URL=https://<backend-host>` and `VITE_WS_URL=wss://<backend-host>/ws`.
- **Backend (`backend/`)**: Requires a persistent Python host (e.g., **Render** or **Railway**) rather than Vercel serverless functions, because `server.py` maintains live `WS /ws` connections, `sim_beds.py` runs a continuous 1-second loop, and `turnwise.db` / `witness.db` require persistent storage.

---

## 9. Repository Structure

```text
turnwise-prototype/
├── backend/
│   ├── server.py               # FastAPI gateway, dose engine, turn validator, SQLite ledger & WS
│   ├── witness.py              # Independent Witness server (:8001) with witness.db
│   ├── sim_beds.py             # 6-bed 16x8 signed telemetry simulator & auto-turn timers
│   └── tests/
│       └── test_bench.py       # Automated pytest bench & security suite
├── frontend/
│   ├── src/
│   │   ├── App.jsx             # Clinical SaaS HUD, Queue, Patient Inspector & Ward Controls
│   │   ├── WardScene.jsx       # React Three Fiber 3D ward canvas & camera rig
│   │   ├── WardModels.jsx      # Detailed beds, nurse station, patient & nurse 3D avatars
│   │   ├── ThermalSheet3D.jsx  # Interactive 3D thermal-sheet sleep history viewer
│   │   ├── HeatmapCanvas.js    # 16x8 YlOrRd pressure-grid & sacrum ROI renderer
│   │   └── index.css           # Tailwind CSS clinical theme
│   ├── tailwind.config.js
│   └── package.json
├── .gitignore
└── start_all.ps1               # Windows launcher for all 4 services
```

*Disclaimer: All ward bed telemetry, patient aliases (`Patient A-01`–`A-06`), and clinical profiles in this prototype are synthetic.*
