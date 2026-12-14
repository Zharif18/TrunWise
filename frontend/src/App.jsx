import React, { useEffect, useRef, useState } from 'react';
import {
  ShieldCheck, ShieldAlert, RotateCcw, WifiOff, AlertTriangle, CheckCircle2,
  Eye, Layers, SlidersHorizontal, Download, Crosshair, UserCheck, X, ChevronUp, ChevronDown, Clock
} from 'lucide-react';
import WardScene from './WardScene';
import ThermalSheet3D from './ThermalSheet3D';
import { drawPressureGrid } from './HeatmapCanvas';

const API = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000';
const WS_URL = import.meta.env.VITE_WS_URL || 'ws://127.0.0.1:8000/ws';

const STATUS_PILL_CLASSES = {
  OVERDUE: 'bg-rose-50 text-rose-700 border border-rose-200',
  DUE_SOON: 'bg-amber-50 text-amber-700 border border-amber-200',
  TURN_READY: 'bg-sky-50 text-sky-700 border border-sky-200',
  SAFE: 'bg-emerald-50 text-emerald-700 border border-emerald-200',
};

const STATUS_LABELS = {
  OVERDUE: 'Overdue',
  DUE_SOON: 'Due Soon',
  TURN_READY: 'Turn Ready',
  SAFE: 'Safe',
};

function SnapshotCanvas({ snap, title }) {
  const ref = useRef();
  useEffect(() => {
    if (ref.current && snap?.grid_16x8) {
      drawPressureGrid(ref.current, snap.grid_16x8, snap.centroid_x, snap.centroid_y);
    }
  }, [snap]);
  if (!snap) return null;
  return (
    <div className="flex flex-col items-center gap-1.5">
      <span className="text-[11px] font-medium text-slate-500">{title}</span>
      <canvas ref={ref} width={108} height={216} className="rounded-lg border border-slate-200 shadow-sm" />
      <span className="text-[10px] text-slate-400 tabular-nums">
        {snap.pose?.replace('_', ' ')} · cx {snap.centroid_x}
      </span>
    </div>
  );
}

function fmtDur(sec) {
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  return h > 0 ? `${h}h ${m}m` : `${m}m`;
}

export default function App() {
  const [state, setState] = useState({
    beds: {},
    queue: [],
    ledger: [],
    audit: { valid: true, total_entries: 0 },
    security_events: [],
    time_scale: 60,
    metrics: {
      turn_compliance_pct: 100,
      avg_alert_to_turn_min: 0,
      alerts_per_patient_day: 0,
      buffered_packets_synced: 0,
      rejected_packets_count: 0,
      total_turns_confirmed: 0,
    },
    hospital_config: {
      turn_interval_sec: 7200,
      relief_required_sec: 900,
      centroid_shift_min: 0.14,
    },
    assignments: {},
    sleep_history: {},
  });

  const [selectedBed, setSelectedBed] = useState('Ward_A_Bed_03');
  const [selectedRecord, setSelectedRecord] = useState(null);
  const [previewSnapshot, setPreviewSnapshot] = useState(null);
  const [toast, setToast] = useState(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [controlsOpen, setControlsOpen] = useState(false);
  const [turnIntervalMin, setTurnIntervalMin] = useState(120);
  const [reliefMin, setReliefMin] = useState(15);
  const [editPseudoId, setEditPseudoId] = useState('');
  const [consentChecked, setConsentChecked] = useState(true);
  const [bedTimerInput, setBedTimerInput] = useState(30);
  const [globalTimerInput, setGlobalTimerInput] = useState(30);

  useEffect(() => {
    fetch(`${API}/state`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => { if (data) setState(data); })
      .catch(() => {});

    let ws;
    let timer;
    const connect = () => {
      ws = new WebSocket(WS_URL);
      ws.onmessage = (e) => setState(JSON.parse(e.data));
      ws.onclose = () => { timer = setTimeout(connect, 1500); };
    };
    connect();
    return () => { clearTimeout(timer); ws && ws.close(); };
  }, []);

  useEffect(() => {
    if (!selectedBed) return;
    const assign = state.assignments?.[selectedBed];
    const b = state.beds?.[selectedBed];
    setEditPseudoId(assign?.pseudonymous_id ?? b?.patient_alias ?? '');
    setConsentChecked(assign?.consent_recorded ?? b?.consent_recorded ?? true);
    if (b?.timer_interval_sec) setBedTimerInput(b.timer_interval_sec);
  }, [selectedBed, state.assignments?.[selectedBed]?.pseudonymous_id, state.assignments?.[selectedBed]?.consent_recorded]);

  const showToast = (msg) => {
    setToast(msg);
    setTimeout(() => setToast(null), 3200);
  };

  const openProtocolSettings = () => {
    const cfg = state.hospital_config || {};
    setTurnIntervalMin(Math.round((cfg.turn_interval_sec ?? 7200) / 60));
    setReliefMin(Math.round((cfg.relief_required_sec ?? 900) / 60));
    setSettingsOpen((prev) => !prev);
  };

  const saveProtocolSettings = async (e) => {
    e.preventDefault();
    const res = await fetch(`${API}/config/thresholds`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        turn_interval_sec: Math.max(60, Number(turnIntervalMin) * 60),
        relief_required_sec: Math.max(60, Number(reliefMin) * 60),
      }),
    });
    const data = await res.json();
    if (!res.ok) showToast(data.detail || 'Failed to update protocol thresholds');
    else {
      setSettingsOpen(false);
      showToast(`Protocol updated: ${turnIntervalMin}m interval / ${reliefMin}m relief`);
    }
  };

  const calibrateBed = async (bedId) => {
    const res = await fetch(`${API}/beds/${bedId}/calibrate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    });
    const data = await res.json();
    if (!res.ok) showToast(data.detail || 'Calibration failed');
    else showToast(`${bedId.replace('Ward_A_', '').replace('_', ' ')} baseline calibrated`);
  };

  const saveAssignment = async (bedId, pseudoId, consent) => {
    const trimmed = (pseudoId || '').trim();
    if (!trimmed) {
      showToast('Patient identifier cannot be empty');
      return;
    }
    const res = await fetch(`${API}/beds/${bedId}/assign`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pseudonymous_id: trimmed, consent_recorded: consent }),
    });
    const data = await res.json();
    if (!res.ok) showToast(data.detail || 'Failed to update assignment');
    else showToast(`Updated ${bedId.replace('Ward_A_', '').replace('_', ' ')} assignment`);
  };

  const sendCommand = async (bedId, action, timeScale = null, timerSec = null) => {
    await fetch(`${API}/sim/command`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ bed_id: bedId, action, time_scale: timeScale, timer_sec: timerSec }),
    });
    const labels = {
      valid_turn: 'Nurse turn initiated',
      fake_nudge: 'Brief shift check initiated',
      offline_cut: 'Offline ring-buffer test initiated',
      replay_attack: 'Packet replay check sent',
      reset_overdue: 'Bed load state reset',
      set_timer: `Bed timer set to ${timerSec}s`,
      set_all_timers: `Ward interval set to ${timerSec}s`,
      set_speed: `Sampling rate set to ${timeScale}x`,
    };
    showToast(labels[action] || 'Command dispatched');
  };

  const confirmTurn = async (bedId) => {
    const res = await fetch(`${API}/turns/confirm`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ bed_id: bedId, nurse_id: 'nurse_ananya' }),
    });
    const data = await res.json();
    if (!res.ok) showToast(data.detail || 'Decompression threshold not yet met');
    else showToast(`Care record signed (${data.entry_hash.slice(0, 10)}…)`);
  };

  const verifyOrTestIntegrity = async () => {
    const res = await fetch(`${API}/demo/tamper`, { method: 'POST' });
    const data = await res.json();
    if (!res.ok) showToast(data.detail);
    else showToast(`Integrity alert triggered on record #${data.tampered_id}`);
  };

  const bed = selectedBed ? state.beds[selectedBed] : null;
  const bedLedger = state.ledger.filter((r) => !selectedBed || r.bed_id === selectedBed);
  const bedSleepHistory = (selectedBed && state.sleep_history?.[selectedBed]) || [];
  const auditValid = state.audit?.valid ?? true;
  const visitingBed = Object.values(state.beds || {}).find((b) => b.nurse_visiting);
  const nurseTargetBed = visitingBed ? visitingBed.bed_id : null;
  const metrics = state.metrics || {};
  const reliefReqMin = Math.round((state.hospital_config?.relief_required_sec ?? 900) / 60);

  return (
    <div className="relative w-screen h-screen bg-[#F8FAFC] text-slate-900 overflow-hidden select-none">
      {/* Full-Bleed 100vh 3D Ward Canvas */}
      <div className="fixed inset-0 z-0">
        <WardScene
          beds={state.beds}
          selectedBed={selectedBed}
          onSelectBed={(id) => { setSelectedBed(id); setSelectedRecord(null); setPreviewSnapshot(null); }}
          previewSnapshot={previewSnapshot}
          nurseTargetBed={nurseTargetBed}
        />
      </div>

      {/* 56px Minimalist Top Navbar */}
      <header className="fixed top-0 inset-x-0 h-14 z-30 bg-white/95 backdrop-blur-md border-b border-slate-200 px-4 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="w-8 h-8 rounded-lg bg-slate-900 text-white flex items-center justify-center shadow-sm">
            <Layers size={16} />
          </div>
          <div className="flex items-baseline gap-2 whitespace-nowrap">
            <span className="font-semibold text-sm tracking-tight text-slate-900">TurnWise</span>
            <span className="text-xs text-slate-400 font-medium hidden xl:inline">Ward A · Pressure &amp; Care Telemetry</span>
          </div>
        </div>

        {/* Grouped KPI Pill Strip */}
        <div className="hidden md:flex items-center bg-slate-50 border border-slate-200 rounded-full px-3 py-1 text-xs text-slate-600 divide-x divide-slate-200 tabular-nums whitespace-nowrap">
          <div className="pr-3 flex items-center gap-1.5">
            <span className="text-slate-400">Compliance</span>
            <span className="font-semibold text-slate-900">{metrics.turn_compliance_pct ?? 100}%</span>
          </div>
          <div className="px-3 flex items-center gap-1.5">
            <span className="text-slate-400">Avg Alert→Turn</span>
            <span className="font-semibold text-slate-900">{metrics.avg_alert_to_turn_min ?? 0}m</span>
          </div>
          <div className="pl-3 flex items-center gap-1.5">
            <span className="text-slate-400">Alerts/Pt</span>
            <span className="font-semibold text-slate-900">{metrics.alerts_per_patient_day ?? 0}</span>
          </div>
        </div>

        {/* Right Actions & Audit Pill */}
        <div className="flex items-center gap-2 relative whitespace-nowrap">
          <button
            onClick={openProtocolSettings}
            className="h-8 px-2.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 text-xs font-medium flex items-center gap-1.5 transition-all duration-150 active:scale-95 whitespace-nowrap"
          >
            <SlidersHorizontal size={13} />
            <span className="hidden lg:inline">Protocol</span>
          </button>
          <a
            href={`${API}/audit/export`}
            download="turnwise_audit.csv"
            className="h-8 px-2.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 text-xs font-medium flex items-center gap-1.5 transition-all duration-150 active:scale-95 no-underline whitespace-nowrap"
          >
            <Download size={13} />
            <span className="hidden lg:inline">Export CSV</span>
          </a>
          <button
            onClick={() => { setSelectedBed(null); setPreviewSnapshot(null); }}
            className="h-8 px-2.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 text-xs font-medium flex items-center gap-1.5 transition-all duration-150 active:scale-95 whitespace-nowrap"
          >
            <Eye size={13} />
            <span className="hidden sm:inline">Ward Overview</span>
          </button>

          <button
            onClick={verifyOrTestIntegrity}
            title="Click to run ledger integrity check"
            className={`h-8 px-3 rounded-full text-xs font-semibold flex items-center gap-1.5 transition-all duration-150 active:scale-95 whitespace-nowrap ${
              auditValid
                ? 'bg-emerald-50 text-emerald-700 border border-emerald-200 hover:bg-emerald-100'
                : 'bg-rose-50 text-rose-700 border border-rose-200 hover:bg-rose-100'
            }`}
          >
            {auditValid ? <ShieldCheck size={14} /> : <ShieldAlert size={14} />}
            <span className="tabular-nums">
              {auditValid
                ? `Chain Verified (${state.audit.total_entries})`
                : `TAMPER DETECTED (row ${state.audit.broken_ids?.join(',')})`}
            </span>
          </button>

          {/* Protocol Settings Popover */}
          {settingsOpen && (
            <form
              onSubmit={saveProtocolSettings}
              className="absolute top-11 right-0 w-72 bg-white border border-slate-200 rounded-xl shadow-lg p-4 z-50 flex flex-col gap-3"
            >
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">Ward Protocol</span>
                <button type="button" onClick={() => setSettingsOpen(false)} className="text-slate-400 hover:text-slate-700">
                  <X size={14} />
                </button>
              </div>
              <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
                Turn Interval (minutes)
                <input
                  type="number"
                  min={1}
                  value={turnIntervalMin}
                  onChange={(e) => setTurnIntervalMin(e.target.value)}
                  className="px-2.5 py-1.5 rounded-lg border border-slate-200 text-xs tabular-nums focus:outline-none focus:ring-2 focus:ring-slate-900/10"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs font-medium text-slate-700">
                Required Relief (minutes)
                <input
                  type="number"
                  min={1}
                  value={reliefMin}
                  onChange={(e) => setReliefMin(e.target.value)}
                  className="px-2.5 py-1.5 rounded-lg border border-slate-200 text-xs tabular-nums focus:outline-none focus:ring-2 focus:ring-slate-900/10"
                />
              </label>
              <button
                type="submit"
                className="w-full py-2 rounded-lg bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold transition-all duration-150 active:scale-95"
              >
                Save Protocol
              </button>
            </form>
          )}
        </div>
      </header>

      {/* Toast Notification */}
      {toast && (
        <div className="fixed top-16 left-1/2 -translate-x-1/2 z-40 bg-slate-900/95 backdrop-blur-md text-white px-3.5 py-1.5 rounded-full text-xs font-medium shadow-md">
          {toast}
        </div>
      )}

      {/* Floating Left Panel: Turn-Next Queue (280px) */}
      <aside className="fixed top-16 bottom-4 left-4 w-[280px] z-20 bg-white/90 backdrop-blur-md border border-slate-200 rounded-xl shadow-sm flex flex-col overflow-hidden">
        <div className="p-4 pb-3 border-b border-slate-100 flex items-center justify-between">
          <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">Turn-Next Queue</span>
          <span className="text-[11px] font-medium text-slate-400 tabular-nums">{state.queue.length} beds</span>
        </div>

        <div className="flex-1 overflow-y-auto p-3 flex flex-col gap-2">
          {state.queue.map((q, idx) => {
            const active = selectedBed === q.bed_id;
            const pillCls = STATUS_PILL_CLASSES[q.status] || STATUS_PILL_CLASSES.SAFE;
            const remSec = state.beds[q.bed_id]?.timer_remaining_sec ?? 0;
            return (
              <div
                key={q.bed_id}
                onClick={() => { setSelectedBed(q.bed_id); setSelectedRecord(null); setPreviewSnapshot(null); }}
                className={`p-3 rounded-xl border cursor-pointer transition-all duration-150 active:scale-[0.98] ${
                  active
                    ? 'bg-slate-50 border-slate-900 shadow-sm'
                    : 'bg-white border-slate-200 hover:border-slate-300 hover:bg-slate-50/60'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-slate-900 tabular-nums">
                    #{idx + 1} · {q.bed_id.replace('Ward_A_', '').replace('_', ' ')}
                  </span>
                  <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${pillCls}`}>
                    {STATUS_LABELS[q.status] || q.status}
                  </span>
                </div>
                <div className="text-[11px] text-slate-500 mt-1 truncate">
                  {q.patient_alias} · {q.inferred_pose.replace('_', ' ')}
                </div>
                <div className="flex items-center justify-between mt-1.5 text-[11px] tabular-nums">
                  <span className="text-slate-600 font-medium">
                    {q.sacrum_unloaded_sec > 0 ? `Relief ${fmtDur(q.sacrum_unloaded_sec)}` : `Loaded ${fmtDur(q.sacrum_loaded_sec)}`}
                  </span>
                  <span className="text-slate-500 flex items-center gap-1">
                    <Clock size={11} /> {remSec}s
                  </span>
                </div>
              </div>
            );
          })}
        </div>

        {state.security_events.length > 0 && (
          <div className="p-3 border-t border-slate-200 bg-rose-50/80 text-[11px]">
            <div className="text-[10px] font-semibold uppercase tracking-wider text-rose-600">Security Event</div>
            <div className="text-rose-800 font-medium mt-0.5 truncate">
              {state.security_events[state.security_events.length - 1].reason}
            </div>
          </div>
        )}
      </aside>

      {/* Floating Right Panel: Patient Inspector (340px) */}
      {selectedBed && (
        <aside className="fixed top-16 bottom-4 right-4 w-[340px] z-20 bg-white/90 backdrop-blur-md border border-slate-200 rounded-xl shadow-sm flex flex-col overflow-y-auto p-4 gap-3">
          {!bed ? (
            <div className="text-xs text-slate-500 py-8 text-center">
              Connecting to {selectedBed.replace('Ward_A_', '').replace('_', ' ')} telemetry…
            </div>
          ) : (
            <>
              {/* Bed & Patient Header */}
              <div className="flex items-start justify-between gap-2 pb-3 border-b border-slate-100">
                <div>
                  <h2 className="text-sm font-semibold text-slate-900">
                    {bed.bed_id.replace('Ward_A_', '').replace('_', ' ')} — {bed.patient_alias}
                  </h2>
                  <p className="text-xs text-slate-500 mt-0.5 tabular-nums">
                    {bed.inferred_pose.replace('_', ' ')} · Moisture {bed.moisture_sacrum} · {bed.temp_sacrum}°C
                  </p>
                </div>
                <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold shrink-0 ${STATUS_PILL_CLASSES[bed.status] || STATUS_PILL_CLASSES.SAFE}`}>
                  {STATUS_LABELS[bed.status] || bed.status}
                </span>
              </div>

              {/* Primary CTA: Turn Now */}
              <button
                onClick={() => sendCommand(bed.bed_id, 'valid_turn')}
                className="w-full py-2.5 px-3 rounded-xl bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold shadow-sm transition-all duration-150 active:scale-95 flex items-center justify-center gap-2"
              >
                <RotateCcw size={14} />
                Turn Now
              </button>

              {/* Repositioning Timer Card */}
              <div className="p-3 rounded-xl bg-slate-50/80 border border-slate-200 flex flex-col gap-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">Repositioning Timer</span>
                  <span className="text-xs font-semibold text-slate-900 tabular-nums">
                    {bed.nurse_visiting ? 'Nurse Turning…' : `${bed.timer_remaining_sec ?? 0}s`}
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <input
                    type="number"
                    min={3}
                    value={bedTimerInput}
                    onChange={(e) => setBedTimerInput(Number(e.target.value))}
                    className="w-20 px-2.5 py-1.5 rounded-lg border border-slate-200 bg-white text-xs tabular-nums focus:outline-none focus:ring-2 focus:ring-slate-900/10"
                  />
                  <button
                    onClick={() => sendCommand(bed.bed_id, 'set_timer', null, bedTimerInput)}
                    className="flex-1 py-1.5 px-2.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 text-xs font-medium transition-all duration-150 active:scale-95"
                  >
                    Set Bed Timer (s)
                  </button>
                </div>
              </div>

              {/* Patient Info & Personalized Care */}
              {bed.patient_profile && (
                <div className="p-3 rounded-xl bg-white border border-slate-200 flex flex-col gap-1.5">
                  <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">Patient Info &amp; Personalized Care</span>
                  <div className="text-xs text-slate-700 tabular-nums">
                    <span className="font-semibold text-slate-900">{bed.patient_profile.age} yrs</span> · {bed.patient_profile.diagnosis}
                  </div>
                  <div className="text-xs text-slate-600">
                    <span className="font-medium text-slate-800">Preferred Side:</span> {bed.patient_profile.preferred_side}
                  </div>
                  <div className="text-xs text-slate-600 leading-relaxed">
                    {bed.patient_profile.personalized_plan}
                  </div>
                </div>
              )}

              {/* Clinical Status & Notes */}
              {bed.clinical_summary && (
                <div className="p-3 rounded-xl bg-white border border-slate-200 flex flex-col gap-1.5">
                  <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">Clinical Status</span>
                  <div className="text-xs text-slate-700">{bed.clinical_summary.doing}</div>
                  <div className="text-xs text-slate-600">{bed.clinical_summary.condition}</div>
                  <div className="text-[11px] text-slate-500">{bed.clinical_summary.skin_risk}</div>
                  <div className="text-xs font-medium text-slate-900 pt-0.5">{bed.clinical_summary.recommended_action}</div>
                </div>
              )}

              {/* Sensor Calibration & DPDP Consent */}
              <div className="p-3 rounded-xl bg-white border border-slate-200 flex flex-col gap-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">Bed Sensor &amp; Privacy</span>
                  <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${
                    bed.calibrated
                      ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                      : 'bg-amber-50 text-amber-700 border border-amber-200'
                  }`}>
                    {bed.calibrated ? 'Calibrated' : 'Uncalibrated'}
                  </span>
                </div>
                <button
                  onClick={() => calibrateBed(bed.bed_id)}
                  className="w-full py-1.5 px-2.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 text-xs font-medium flex items-center justify-center gap-1.5 transition-all duration-150 active:scale-95"
                >
                  <Crosshair size={13} /> Calibrate Mat Baseline
                </button>
                <div className="flex items-center gap-1.5">
                  <input
                    type="text"
                    value={editPseudoId}
                    onChange={(e) => setEditPseudoId(e.target.value)}
                    placeholder="Pseudonymous ID"
                    className="flex-1 min-w-0 px-2.5 py-1.5 rounded-lg border border-slate-200 bg-white text-xs focus:outline-none focus:ring-2 focus:ring-slate-900/10"
                  />
                  <button
                    onClick={() => saveAssignment(bed.bed_id, editPseudoId, consentChecked)}
                    className="py-1.5 px-2.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 text-xs font-medium transition-all duration-150 active:scale-95"
                  >
                    Save ID
                  </button>
                </div>
                <label className="flex items-center justify-between text-xs text-slate-600 cursor-pointer">
                  <span className="flex items-center gap-1.5 font-medium"><UserCheck size={13} /> DPDP Consent Recorded</span>
                  <input
                    type="checkbox"
                    checked={consentChecked}
                    onChange={(e) => {
                      const next = e.target.checked;
                      setConsentChecked(next);
                      saveAssignment(bed.bed_id, editPseudoId, next);
                    }}
                    className="rounded border-slate-300 text-slate-900 focus:ring-slate-900"
                  />
                </label>
              </div>

              {/* Confirm Turn & Sign Ledger */}
              <button
                onClick={() => confirmTurn(bed.bed_id)}
                disabled={!bed.turn_ready}
                className={`w-full py-2 px-3 rounded-xl text-xs font-semibold flex items-center justify-center gap-1.5 transition-all duration-150 ${
                  bed.turn_ready
                    ? 'border border-emerald-200 bg-emerald-50 hover:bg-emerald-100 text-emerald-800 active:scale-95 cursor-pointer'
                    : 'border border-slate-200 bg-slate-50 text-slate-400 cursor-not-allowed'
                }`}
              >
                <CheckCircle2 size={14} />
                {bed.turn_ready ? 'Confirm Turn & Sign Ledger' : `Requires >=${reliefReqMin}m Relief + Centroid Shift`}
              </button>

              {/* Before vs After 16x8 Pressure Map */}
              <div className="p-3 rounded-xl bg-white border border-slate-200 flex flex-col gap-2">
                <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  {selectedRecord ? `Record #${selectedRecord.id} Comparison` : '16×8 Pressure Distribution'}
                </span>
                <div className="flex justify-around pt-1">
                  <SnapshotCanvas
                    snap={selectedRecord ? selectedRecord.before_snapshot : bed.before_snapshot}
                    title="Before Turn"
                  />
                  <SnapshotCanvas
                    snap={selectedRecord ? selectedRecord.after_snapshot : { grid_16x8: bed.grid_16x8, centroid_x: bed.centroid_x, centroid_y: bed.centroid_y, pose: bed.inferred_pose }}
                    title={selectedRecord ? 'After Turn' : 'Current Live'}
                  />
                </div>
              </div>

              {/* Sleep History · 3D Thermal Sheets */}
              <div className="p-3 rounded-xl bg-white border border-slate-200 flex flex-col gap-2.5">
                <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  Sleep History · 3D Thermal Sheets ({bedSleepHistory.length})
                </span>
                {bedSleepHistory.map((h) => {
                  const isPreview = previewSnapshot?.id === h.id;
                  return (
                    <div
                      key={h.id}
                      className={`p-2.5 rounded-xl border flex flex-col gap-2 ${
                        isPreview ? 'border-slate-900 bg-slate-50' : 'border-slate-200 bg-slate-50/40'
                      }`}
                    >
                      <ThermalSheet3D snap={h} height={110} />
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-semibold text-slate-800 capitalize tabular-nums">
                          {h.pose.replace('_', ' ')} · {fmtDur(h.duration_sec)}
                        </span>
                        <button
                          onClick={() => setPreviewSnapshot(isPreview ? null : h)}
                          className={`px-2 py-1 rounded-lg text-[11px] font-medium transition-all duration-150 active:scale-95 ${
                            isPreview
                              ? 'bg-slate-900 text-white'
                              : 'border border-slate-200 bg-white hover:bg-slate-50 text-slate-700'
                          }`}
                        >
                          {isPreview ? 'Exit Preview' : 'View on 3D Bed'}
                        </button>
                      </div>
                      <p className="text-[11px] text-slate-600 leading-snug">{h.clinical_note}</p>
                      <div className="text-[10px] text-slate-400 tabular-nums">
                        Moisture {h.moisture_sacrum} · Temp {h.temp_sacrum}°C
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* Client Care Ledger */}
              <div className="p-3 rounded-xl bg-white border border-slate-200 flex flex-col gap-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">Care Ledger</span>
                  <button
                    onClick={verifyOrTestIntegrity}
                    className="px-2 py-0.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-600 text-[10px] font-medium transition-all duration-150 active:scale-95"
                  >
                    Audit Integrity Check
                  </button>
                </div>
                {bedLedger.length === 0 ? (
                  <p className="text-[11px] text-slate-400">No verified turns logged for this bed yet.</p>
                ) : (
                  <div className="flex flex-col gap-1.5">
                    {bedLedger.map((r) => (
                      <div
                        key={r.id}
                        onClick={() => setSelectedRecord(r)}
                        className={`p-2 rounded-lg border text-[11px] cursor-pointer transition-all ${
                          state.audit.broken_ids?.includes(r.id)
                            ? 'border-rose-200 bg-rose-50 text-rose-800'
                            : selectedRecord?.id === r.id
                              ? 'border-slate-900 bg-slate-50'
                              : 'border-slate-200 bg-white hover:bg-slate-50'
                        }`}
                      >
                        <div className="font-semibold tabular-nums">
                          #{r.id} · {r.nurse_id} ({fmtDur(r.sacrum_unloaded_sec)} relief)
                        </div>
                        <div className="font-mono text-[10px] text-slate-400 truncate">
                          {r.entry_hash.slice(0, 22)}…
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </>
          )}
        </aside>
      )}

      {/* Historical 3D Preview Banner */}
      {previewSnapshot && (
        <div className="fixed bottom-16 left-1/2 -translate-x-1/2 z-30 bg-slate-900/95 backdrop-blur-md text-white px-4 py-2 rounded-full text-xs font-medium shadow-lg flex items-center gap-3">
          <span>Viewing Historical 3D Sheet ({previewSnapshot.pose.replace('_', ' ')})</span>
          <button
            onClick={() => setPreviewSnapshot(null)}
            className="bg-white text-slate-900 px-2.5 py-0.5 rounded-full text-[11px] font-semibold transition-all active:scale-95"
          >
            Return to Live
          </button>
        </div>
      )}

      {/* Collapsible Floating Pill Dock at Bottom-Center */}
      <div className="fixed bottom-4 left-1/2 -translate-x-1/2 z-30 flex flex-col items-center gap-2">
        {controlsOpen && (
          <div className="bg-white/95 backdrop-blur-md border border-slate-200 rounded-2xl shadow-lg p-3 flex flex-wrap items-center justify-center gap-2 max-w-[780px]">
            <button
              onClick={() => selectedBed && sendCommand(selectedBed, 'fake_nudge')}
              className="px-2.5 py-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 text-xs font-medium transition-all active:scale-95"
            >
              Brief Shift Check
            </button>
            <button
              onClick={() => selectedBed && sendCommand(selectedBed, 'offline_cut')}
              className="px-2.5 py-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 text-xs font-medium flex items-center gap-1 transition-all active:scale-95"
            >
              <WifiOff size={12} /> Offline Buffer Sync
            </button>
            <button
              onClick={() => selectedBed && sendCommand(selectedBed, 'replay_attack')}
              className="px-2.5 py-1.5 rounded-lg border border-rose-200 bg-rose-50 hover:bg-rose-100 text-rose-700 text-xs font-medium flex items-center gap-1 transition-all active:scale-95"
            >
              <AlertTriangle size={12} /> Packet Integrity Check
            </button>
            <button
              onClick={() => selectedBed && sendCommand(selectedBed, 'reset_overdue')}
              className="px-2.5 py-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 text-xs font-medium transition-all active:scale-95"
            >
              Reset Load State
            </button>

            <div className="h-4 w-px bg-slate-200 mx-1" />

            <div className="flex items-center gap-1.5 text-xs">
              <span className="text-slate-500 font-medium">Ward Interval (s):</span>
              <input
                type="number"
                min={5}
                value={globalTimerInput}
                onChange={(e) => setGlobalTimerInput(Number(e.target.value))}
                className="w-14 px-2 py-1 rounded-lg border border-slate-200 bg-white text-xs tabular-nums"
              />
              <button
                onClick={() => sendCommand('Ward_A_Bed_01', 'set_all_timers', null, globalTimerInput)}
                className="px-2.5 py-1 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 text-xs font-medium transition-all active:scale-95"
              >
                Apply All
              </button>
            </div>

            <div className="h-4 w-px bg-slate-200 mx-1" />

            <div className="flex items-center gap-1 text-xs">
              {[1, 60, 120].map((sp) => (
                <button
                  key={sp}
                  onClick={() => sendCommand('Ward_A_Bed_01', 'set_speed', sp)}
                  className={`px-2 py-1 rounded-lg text-xs font-medium tabular-nums transition-all active:scale-95 ${
                    state.time_scale === sp
                      ? 'bg-slate-900 text-white'
                      : 'border border-slate-200 bg-white hover:bg-slate-50 text-slate-600'
                  }`}
                >
                  {sp}x
                </button>
              ))}
            </div>
          </div>
        )}

        <button
          onClick={() => setControlsOpen((o) => !o)}
          className="px-4 py-1.5 rounded-full bg-white/90 backdrop-blur-md border border-slate-200 shadow-sm hover:bg-white text-slate-700 text-xs font-semibold flex items-center gap-1.5 transition-all duration-150 active:scale-95"
        >
          <span>Ward Controls</span>
          {controlsOpen ? <ChevronDown size={13} /> : <ChevronUp size={13} />}
        </button>
      </div>
    </div>
  );
}
