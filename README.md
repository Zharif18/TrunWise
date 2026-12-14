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

## How It Works

```mermaid
flowchart LR
    A["Bed node or simulator"] -->|"HMAC-signed 16 x 8 telemetry"| B["FastAPI gateway on port 8000"]
    B --> C["Dose engine and turn validator"]
    C --> D["Turn-next queue and 3D dashboard"]
    C --> E["Hash-chained SQLite ledger"]
    E -->|"Chain head"| F["Independent witness on port 8001"]
    B -->|"WebSocket updates"| D
```

1. A bed node sends a timestamped, HMAC-signed telemetry packet with a `16 x 8` grid, centroid, pose, and sacral timer values.
2. The gateway checks the registered device, signature, timestamp, and monotonic packet counter.
3. The dose engine maintains loaded and unloaded durations and ranks each bed for nursing attention.
4. A reposition is marked as a valid turn only after centroid movement and the configured decompression duration are both satisfied.
5. The confirmed turn is added to the append-only ledger and the latest chain head is sent to the witness service.

## Data Flow and Storage

The prototype uses two SQLite databases:

- `backend/turnwise.db` stores devices, ward assignments, live dose state, telemetry summaries, hospital configuration, sleep history, and the turn ledger.
- `backend/witness.db` stores the independently recorded latest chain head and entry count.

SQLite files and cache directories are ignored by Git. Ledger update and delete operations are blocked by database triggers.

## Prerequisites

- Windows 10 or 11
- Python 3.10 or newer
- Node.js 18 or newer
- npm

Install the backend Python dependencies:

```powershell
py -m pip install fastapi uvicorn pydantic pytest httpx
```

Install the frontend dependencies:

```powershell
cd frontend
npm install
```

## Run the Prototype

The repository includes `start_all.ps1`, which starts the witness, gateway, simulator, and Vite frontend.

```powershell
cd <repository-root>
powershell -ExecutionPolicy Bypass -File .\start_all.ps1
```

The services are available at:

| Service | Address |
|---|---|
| 3D frontend | http://localhost:5173 |
| Ward gateway | http://localhost:8000 |
| Independent witness | http://localhost:8001 |

To start each process in separate terminals:

```powershell
py backend/witness.py
py backend/server.py
py backend/sim_beds.py
cd frontend
npm run dev
```

## Dashboard and Controls

Open http://localhost:5173 to view:

- a live, ranked turn-next queue;
- six interactive 3D ward beds;
- nurse and patient avatars;
- live `16 x 8` pressure heatmaps;
- patient assignment and DPDP-style consent fields;
- protocol threshold settings;
- bed timers and demo scenario controls;
- before-and-after pressure snapshots;
- the SHA-256 care ledger and audit status.

## Configuration

The frontend uses these optional environment variables:

| Variable | Default |
|---|---|
| `VITE_API_URL` | `http://127.0.0.1:8000` |
| `VITE_WS_URL` | `ws://127.0.0.1:8000/ws` |

The backend supports:

| Variable | Default |
|---|---|
| `TURNWISE_DB_PATH` | `backend/turnwise.db` |
| `WITNESS_URL` | `http://127.0.0.1:8001/head` |

The witness service can receive `WITNESS_DB_PATH` for an alternate SQLite database location.

## Main API

| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/ingest` | Validate and process signed bed telemetry |
| `POST` | `/turns/confirm` | Confirm a sensor-verifiable reposition |
| `POST` | `/beds/{bed_id}/calibrate` | Record an empty-bed pressure baseline |
| `POST` | `/beds/{bed_id}/assign` | Update pseudonymous patient and consent state |
| `POST` | `/config/thresholds` | Update turn and relief thresholds |
| `GET` | `/state` | Read the complete current ward state |
| `GET` | `/metrics/ward` | Read compliance and packet-quality metrics |
| `GET` | `/audit/verify` | Verify the ledger and witness head |
| `GET` | `/audit/export` | Export turn records as CSV |
| `POST` | `/sim/command` | Send a demo scenario command |
| `WS` | `/ws` | Receive live ward-state updates |

## Verification

Run the backend test suite:

```powershell
py -m pytest backend/tests/test_bench.py -v
```

Build the frontend:

```powershell
cd frontend
npm run build
```

The automated bench suite covers valid and fake turns, signature and replay checks, calibration, assignments, configurable thresholds, metrics, audit verification, and CSV export.

## Security and Privacy

- The demo uses no cameras or audio.
- The frontend and database use pseudonymous patient identifiers.
- Device packets are checked for registered IDs, HMAC signatures, and monotonic counters.
- The ledger uses SHA-256 records linked by `prev_hash` and `entry_hash`.
- The witness service records the chain head outside the main ward database.
- Ledger updates and deletes are rejected by SQLite triggers.
- The prototype is tamper-evident, not tamper-proof.
- HMAC secrets and database files must be managed securely in a production deployment.

## Repository Layout

```text
TrunWise/
├── backend/
│   ├── server.py
│   ├── witness.py
│   ├── sim_beds.py
│   └── tests/
│       └── test_bench.py
├── frontend/
│   ├── src/
│   │   ├── App.jsx
│   │   ├── WardScene.jsx
│   │   ├── WardModels.jsx
│   │   ├── ThermalSheet3D.jsx
│   │   └── HeatmapCanvas.js
│   ├── package.json
│   └── vite.config.js
├── start_all.ps1
└── README.md
```

## Deployment Notes

The frontend can be deployed to a static host such as Vercel. Set `VITE_API_URL` and `VITE_WS_URL` to the public backend addresses.

The FastAPI gateway and witness service require persistent Python hosts because they maintain WebSocket connections and SQLite state. Render, Railway, or a self-hosted server are suitable options. Production storage should use a persistent volume or managed database-compatible architecture.

All patient, sensor, and ward data in the included simulator is synthetic.

## Clinical Status

TurnWise demonstrates a feasible low-cost pressure-relief workflow but has not been clinically validated. Any hospital deployment requires ethics review, clinical workflow validation, hardware calibration, privacy review, medical-device regulatory review, and integration with the hospital's existing records and incident systems.
