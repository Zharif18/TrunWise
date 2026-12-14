import React, { useEffect, useMemo, useRef } from 'react';
import { useFrame } from '@react-three/fiber';
import { Html, RoundedBox } from '@react-three/drei';
import * as THREE from 'three';
import { drawPressureGrid } from './HeatmapCanvas';

const STATUS_COLORS = {
  OVERDUE: '#e11d48',
  DUE_SOON: '#d97706',
  TURN_READY: '#0284c7',
  SAFE: '#10b981',
};

function fmtDuration(sec) {
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  return h > 0 ? `${h}h ${m}m` : `${m}m`;
}

/**
 * Articulated 3D human patient lying on the mattress.
 * Smoothly interpolates between supine, left_lateral, and right_lateral poses.
 */
export function PatientAvatar({ pose = 'supine', position = [0, 0.68, 0], scale = 1, gownColor = '#60a5fa' }) {
  const rootRef = useRef();
  const leftLegRef = useRef();
  const rightLegRef = useRef();
  const leftArmRef = useRef();
  const rightArmRef = useRef();

  useFrame((_, delta) => {
    if (!rootRef.current) return;
    const k = Math.min(1, delta * 5);

    // Target body roll & lateral offset on mattress
    const targetRotZ = pose === 'left_lateral' ? 1.15 : pose === 'right_lateral' ? -1.15 : 0;
    const targetX = pose === 'left_lateral' ? -0.20 : pose === 'right_lateral' ? 0.20 : 0;

    rootRef.current.rotation.z = THREE.MathUtils.lerp(rootRef.current.rotation.z, targetRotZ, k);
    rootRef.current.position.x = THREE.MathUtils.lerp(rootRef.current.position.x, position[0] + targetX, k);

    // Subtle knee bend when on side
    const kneeBend = pose === 'supine' ? 0 : 0.35;
    if (leftLegRef.current && rightLegRef.current) {
      leftLegRef.current.rotation.x = THREE.MathUtils.lerp(leftLegRef.current.rotation.x, kneeBend, k);
      rightLegRef.current.rotation.x = THREE.MathUtils.lerp(rightLegRef.current.rotation.x, kneeBend * 0.7, k);
    }
    if (leftArmRef.current && rightArmRef.current) {
      const armRot = pose === 'supine' ? 0 : 0.3;
      leftArmRef.current.rotation.z = THREE.MathUtils.lerp(leftArmRef.current.rotation.z, armRot, k);
      rightArmRef.current.rotation.z = THREE.MathUtils.lerp(rightArmRef.current.rotation.z, -armRot, k);
    }
  });

  const skin = '#f1c27d';
  const pants = '#334155';

  return (
    <group ref={rootRef} position={position} scale={scale}>
      {/* Head */}
      <mesh position={[0, 0.08, -0.78]} castShadow>
        <sphereGeometry args={[0.13, 18, 18]} />
        <meshStandardMaterial color={skin} roughness={0.6} />
      </mesh>
      {/* Torso (Hospital Gown) */}
      <RoundedBox args={[0.38, 0.18, 0.58]} radius={0.06} position={[0, 0.04, -0.34]} castShadow>
        <meshStandardMaterial color={gownColor} roughness={0.7} />
      </RoundedBox>
      {/* Pelvis */}
      <RoundedBox args={[0.36, 0.17, 0.24]} radius={0.05} position={[0, 0.03, 0.05]} castShadow>
        <meshStandardMaterial color={pants} roughness={0.7} />
      </RoundedBox>
      {/* Left & Right Arms */}
      <group ref={leftArmRef} position={[-0.24, 0.04, -0.45]}>
        <RoundedBox args={[0.09, 0.09, 0.48]} radius={0.03} position={[0, 0, 0.16]} castShadow>
          <meshStandardMaterial color={skin} roughness={0.6} />
        </RoundedBox>
      </group>
      <group ref={rightArmRef} position={[0.24, 0.04, -0.45]}>
        <RoundedBox args={[0.09, 0.09, 0.48]} radius={0.03} position={[0, 0, 0.16]} castShadow>
          <meshStandardMaterial color={skin} roughness={0.6} />
        </RoundedBox>
      </group>
      {/* Left & Right Legs */}
      <group ref={leftLegRef} position={[-0.10, 0.03, 0.20]}>
        <RoundedBox args={[0.13, 0.13, 0.68]} radius={0.04} position={[0, 0, 0.34]} castShadow>
          <meshStandardMaterial color={pants} roughness={0.7} />
        </RoundedBox>
      </group>
      <group ref={rightLegRef} position={[0.10, 0.03, 0.20]}>
        <RoundedBox args={[0.13, 0.13, 0.68]} radius={0.04} position={[0, 0, 0.34]} castShadow>
          <meshStandardMaterial color={pants} roughness={0.7} />
        </RoundedBox>
      </group>
    </group>
  );
}

/**
 * Articulated 3D Nurse Avatar that walks along the ward aisle to urgent/selected beds.
 */
export function NurseAvatar({ targetBedId, bedPositions }) {
  const nurseRef = useRef();
  const lLegRef = useRef();
  const rLegRef = useRef();
  const lArmRef = useRef();
  const rArmRef = useRef();

  const targetPos = useMemo(() => {
    if (targetBedId && bedPositions[targetBedId]) {
      const [bx, , bz] = bedPositions[targetBedId];
      // Stand right beside the bed
      return new THREE.Vector3(bx + 1.08, 0, bz);
    }
    return new THREE.Vector3(-5.3, 0, 0.2); // Home at Nurse Station
  }, [targetBedId, bedPositions]);
  const direction = useMemo(() => new THREE.Vector3(), []);

  useFrame(({ clock }, delta) => {
    if (!nurseRef.current) return;
    const pos = nurseRef.current.position;
    const dist = pos.distanceTo(targetPos);

    if (dist > 0.08) {
      direction.copy(targetPos).sub(pos).normalize();
      const step = Math.min(dist, delta * 4.5);
      pos.addScaledVector(direction, step);

      const yaw = Math.atan2(direction.x, direction.z);
      nurseRef.current.rotation.y = yaw;

      // Walking limb swing
      const t = clock.getElapsedTime() * 10;
      const swing = Math.sin(t) * 0.48;
      if (lLegRef.current) lLegRef.current.rotation.x = swing;
      if (rLegRef.current) rLegRef.current.rotation.x = -swing;
      if (lArmRef.current) lArmRef.current.rotation.x = -swing * 0.7;
      if (rArmRef.current) rArmRef.current.rotation.x = swing * 0.7;
    } else {
      // Face the bed (-X) when standing beside a patient
      if (targetBedId) {
        nurseRef.current.rotation.y = THREE.MathUtils.lerp(nurseRef.current.rotation.y, -Math.PI / 2, 0.2);
      }
      if (lLegRef.current) lLegRef.current.rotation.x = THREE.MathUtils.lerp(lLegRef.current.rotation.x, 0, 0.2);
      if (rLegRef.current) rLegRef.current.rotation.x = THREE.MathUtils.lerp(rLegRef.current.rotation.x, 0, 0.2);
      if (lArmRef.current) lArmRef.current.rotation.x = THREE.MathUtils.lerp(lArmRef.current.rotation.x, 0, 0.2);
      if (rArmRef.current) rArmRef.current.rotation.x = THREE.MathUtils.lerp(rArmRef.current.rotation.x, 0, 0.2);
    }
  });

  return (
    <group ref={nurseRef} position={[-5.3, 0, 0.2]}>
      {/* Legs */}
      <group ref={lLegRef} position={[-0.09, 0.48, 0]}>
        <RoundedBox args={[0.12, 0.48, 0.12]} radius={0.03} position={[0, -0.24, 0]} castShadow>
          <meshStandardMaterial color="#0f766e" />
        </RoundedBox>
      </group>
      <group ref={rLegRef} position={[0.09, 0.48, 0]}>
        <RoundedBox args={[0.12, 0.48, 0.12]} radius={0.03} position={[0, -0.24, 0]} castShadow>
          <meshStandardMaterial color="#0f766e" />
        </RoundedBox>
      </group>
      {/* Scrubs Torso */}
      <RoundedBox args={[0.34, 0.48, 0.20]} radius={0.05} position={[0, 0.74, 0]} castShadow>
        <meshStandardMaterial color="#14b8a6" />
      </RoundedBox>
      {/* Arms */}
      <group ref={lArmRef} position={[-0.22, 0.90, 0]}>
        <RoundedBox args={[0.09, 0.40, 0.09]} radius={0.03} position={[0, -0.18, 0]} castShadow>
          <meshStandardMaterial color="#f1c27d" />
        </RoundedBox>
      </group>
      <group ref={rArmRef} position={[0.22, 0.90, 0]}>
        <RoundedBox args={[0.09, 0.40, 0.09]} radius={0.03} position={[0, -0.18, 0]} castShadow>
          <meshStandardMaterial color="#f1c27d" />
        </RoundedBox>
      </group>
      {/* Head + Cap */}
      <mesh position={[0, 1.12, 0]} castShadow>
        <sphereGeometry args={[0.13, 16, 16]} />
        <meshStandardMaterial color="#f1c27d" />
      </mesh>
      <mesh position={[0, 1.24, -0.02]}>
        <boxGeometry args={[0.18, 0.06, 0.12]} />
        <meshStandardMaterial color="#ffffff" />
      </mesh>
      <Html position={[0, 1.48, 0]} center zIndexRange={[10, 0]}>
        <div style={{
          background: 'rgba(255, 255, 255, 0.90)',
          backdropFilter: 'blur(8px)',
          WebkitBackdropFilter: 'blur(8px)',
          color: '#0f172a',
          border: '1px solid #e2e8f0',
          padding: '3px 9px',
          borderRadius: 9999,
          fontSize: 10,
          fontWeight: 600,
          whiteSpace: 'nowrap',
          boxShadow: '0 2px 6px rgba(15, 23, 42, 0.08)',
          display: 'flex',
          alignItems: 'center',
          gap: 5,
          fontFamily: 'Inter, system-ui, sans-serif',
        }}>
          <span style={{ width: 6, height: 6, borderRadius: '50%', background: '#0d9488', display: 'inline-block' }} />
          Nurse Ananya
        </div>
      </Html>
    </group>
  );
}

/**
 * Detailed Clinical Nurse Station (Counter, Dual Monitors, Chair, Chart Rack).
 */
export function DetailedNurseStation() {
  return (
    <group position={[-6.4, 0, 0]}>
      {/* Main Reception Desk */}
      <RoundedBox args={[1.15, 0.92, 3.2]} radius={0.05} position={[0, 0.46, 0]} castShadow receiveShadow>
        <meshStandardMaterial color="#1e3a8a" roughness={0.4} />
      </RoundedBox>
      {/* Desk Countertop */}
      <RoundedBox args={[1.25, 0.07, 3.3]} radius={0.02} position={[0, 0.94, 0]} castShadow>
        <meshStandardMaterial color="#f8fafc" roughness={0.3} />
      </RoundedBox>
      {/* Dual Ward Monitors */}
      <mesh position={[0.15, 1.18, -0.55]} rotation={[0, Math.PI / 2, 0]} castShadow>
        <boxGeometry args={[0.62, 0.36, 0.04]} />
        <meshStandardMaterial color="#0f172a" />
      </mesh>
      <mesh position={[0.18, 1.18, -0.55]} rotation={[0, Math.PI / 2, 0]}>
        <planeGeometry args={[0.56, 0.30]} />
        <meshBasicMaterial color="#38bdf8" />
      </mesh>
      <mesh position={[0.15, 1.18, 0.55]} rotation={[0, Math.PI / 2, 0]} castShadow>
        <boxGeometry args={[0.62, 0.36, 0.04]} />
        <meshStandardMaterial color="#0f172a" />
      </mesh>
      <mesh position={[0.18, 1.18, 0.55]} rotation={[0, Math.PI / 2, 0]}>
        <planeGeometry args={[0.56, 0.30]} />
        <meshBasicMaterial color="#4ade80" />
      </mesh>
      {/* Desk Chair */}
      <RoundedBox args={[0.42, 0.10, 0.42]} radius={0.03} position={[-0.75, 0.45, 0]}>
        <meshStandardMaterial color="#334155" />
      </RoundedBox>
      <RoundedBox args={[0.08, 0.45, 0.38]} radius={0.02} position={[-0.92, 0.70, 0]}>
        <meshStandardMaterial color="#334155" />
      </RoundedBox>
      <Html position={[0, 1.65, 0]} center zIndexRange={[10, 0]}>
        <div style={{
          background: 'rgba(255, 255, 255, 0.90)',
          backdropFilter: 'blur(8px)',
          WebkitBackdropFilter: 'blur(8px)',
          color: '#0f172a',
          border: '1px solid #e2e8f0',
          padding: '3px 10px',
          borderRadius: 9999,
          fontSize: 10.5,
          fontWeight: 600,
          whiteSpace: 'nowrap',
          boxShadow: '0 2px 6px rgba(15, 23, 42, 0.08)',
          fontFamily: 'Inter, system-ui, sans-serif',
        }}>
          Central Nurse Station
        </div>
      </Html>
    </group>
  );
}

/**
 * Detailed Hospital Bed with Pillow, IV Stand, Bedside Monitor, 16x8 Thermal Sheet, and Patient Avatar.
 */
export function DetailedHospitalBed({ bedId, data, position, selected, onSelect, previewSnapshot }) {
  const beaconRef = useRef();
  const canvas = useMemo(() => {
    const c = document.createElement('canvas');
    c.width = 256;
    c.height = 512;
    return c;
  }, []);

  const texture = useMemo(() => {
    const t = new THREE.CanvasTexture(canvas);
    t.colorSpace = THREE.SRGBColorSpace;
    return t;
  }, [canvas]);

  const activeSnap = previewSnapshot || data;

  useEffect(() => {
    if (activeSnap?.grid_16x8) {
      drawPressureGrid(canvas, activeSnap.grid_16x8, activeSnap.centroid_x, activeSnap.centroid_y);
      texture.needsUpdate = true;
    }
  }, [activeSnap, canvas, texture]);

  const status = data?.status || 'SAFE';
  const statusColor = previewSnapshot ? '#7c3aed' : (STATUS_COLORS[status] || '#1f497d');

  useFrame(({ clock }) => {
    if (beaconRef.current && status === 'OVERDUE' && !previewSnapshot) {
      const s = 1 + 0.25 * Math.sin(clock.getElapsedTime() * 5);
      beaconRef.current.scale.set(s, s, s);
    } else if (beaconRef.current) {
      beaconRef.current.scale.set(1, 1, 1);
    }
  });

  const labelText = previewSnapshot
    ? `Snapshot · ${previewSnapshot.pose.replace('_', ' ')}`
    : !data
      ? 'Connecting'
      : data.nurse_visiting
        ? `Turning · ${data.inferred_pose.replace('_', ' ')}`
        : `${data.timer_remaining_sec ?? 0}s`;

  const pose = previewSnapshot ? previewSnapshot.pose : (data?.inferred_pose || 'supine');

  return (
    <group
      name={bedId}
      position={position}
      onClick={(e) => {
        e.stopPropagation();
        onSelect(bedId);
      }}
    >
      {selected && (
        <mesh position={[0, 0.02, 0]} rotation={[-Math.PI / 2, 0, 0]}>
          <ringGeometry args={[1.50, 1.68, 48]} />
          <meshBasicMaterial color={previewSnapshot ? '#7c3aed' : '#002060'} />
        </mesh>
      )}

      {/* Bed Frame & Legs */}
      <RoundedBox args={[1.48, 0.22, 2.58]} radius={0.04} position={[0, 0.30, 0]} castShadow receiveShadow>
        <meshStandardMaterial color={selected ? '#1e3a8a' : '#334155'} roughness={0.45} />
      </RoundedBox>
      {[[-0.65, -1.15], [0.65, -1.15], [-0.65, 1.15], [0.65, 1.15]].map(([lx, lz], i) => (
        <mesh key={i} position={[lx, 0.11, lz]} castShadow>
          <cylinderGeometry args={[0.04, 0.04, 0.22, 12]} />
          <meshStandardMaterial color="#475569" metalness={0.5} />
        </mesh>
      ))}

      {/* Headboard & Footboard */}
      <RoundedBox args={[1.50, 0.72, 0.09]} radius={0.03} position={[0, 0.62, -1.27]} castShadow>
        <meshStandardMaterial color="#cbd5e1" roughness={0.35} />
      </RoundedBox>
      <RoundedBox args={[1.50, 0.44, 0.08]} radius={0.03} position={[0, 0.48, 1.27]} castShadow>
        <meshStandardMaterial color="#cbd5e1" roughness={0.35} />
      </RoundedBox>

      {/* Side Rails */}
      <mesh position={[-0.75, 0.58, -0.15]}>
        <boxGeometry args={[0.04, 0.22, 1.40]} />
        <meshStandardMaterial color="#94a3b8" metalness={0.45} roughness={0.3} />
      </mesh>
      <mesh position={[0.75, 0.58, -0.15]}>
        <boxGeometry args={[0.04, 0.22, 1.40]} />
        <meshStandardMaterial color="#94a3b8" metalness={0.45} roughness={0.3} />
      </mesh>

      {/* Contoured Mattress + Pillow */}
      <RoundedBox args={[1.34, 0.18, 2.40]} radius={0.04} position={[0, 0.50, 0]} castShadow receiveShadow>
        <meshStandardMaterial color="#f8fafc" roughness={0.7} />
      </RoundedBox>
      <RoundedBox args={[0.68, 0.09, 0.36]} radius={0.04} position={[0, 0.63, -0.92]} castShadow>
        <meshStandardMaterial color="#ffffff" roughness={0.8} />
      </RoundedBox>

      {/* Live 16x8 Thermal/Pressure Sheet Texture on Mattress */}
      <mesh position={[0, 0.595, 0.05]} rotation={[-Math.PI / 2, 0, 0]}>
        <planeGeometry args={[1.22, 2.22]} />
        <meshBasicMaterial map={texture} />
      </mesh>

      {/* Articulated 3D Patient Avatar lying on the Thermal Sheet */}
      <PatientAvatar pose={pose} position={[0, 0.65, 0.08]} />

      {/* IV Pole & Drip Bag */}
      <mesh position={[-0.82, 0.95, -1.15]} castShadow>
        <cylinderGeometry args={[0.02, 0.02, 1.90, 10]} />
        <meshStandardMaterial color="#94a3b8" metalness={0.7} />
      </mesh>
      <RoundedBox args={[0.10, 0.18, 0.06]} radius={0.02} position={[-0.74, 1.72, -1.15]}>
        <meshStandardMaterial color="#bae6fd" transparent opacity={0.85} />
      </RoundedBox>

      {/* ESP32 Bed Node + Status Beacon */}
      <mesh position={[0.74, 0.48, 0.35]}>
        <boxGeometry args={[0.10, 0.14, 0.26]} />
        <meshStandardMaterial color="#0f172a" />
      </mesh>
      <mesh ref={beaconRef} position={[0.74, 0.62, 0.35]}>
        <sphereGeometry args={[0.075, 16, 16]} />
        <meshStandardMaterial color={statusColor} emissive={statusColor} emissiveIntensity={1.2} />
      </mesh>

      {/* Sleek Frosted-Glass 3D Floating Pill */}
      <Html position={[0, 1.35, -0.65]} center zIndexRange={[10, 0]}>
        <div
          onClick={() => onSelect(bedId)}
          style={{
            cursor: 'pointer',
            background: selected ? 'rgba(15, 23, 42, 0.92)' : 'rgba(255, 255, 255, 0.88)',
            backdropFilter: 'blur(10px)',
            WebkitBackdropFilter: 'blur(10px)',
            color: selected ? '#ffffff' : '#0f172a',
            border: selected ? '1px solid #334155' : '1px solid #e2e8f0',
            borderRadius: '9999px',
            padding: '4px 10px',
            fontSize: '11px',
            fontWeight: 600,
            whiteSpace: 'nowrap',
            boxShadow: '0 4px 12px rgba(15, 23, 42, 0.08)',
            display: 'flex',
            alignItems: 'center',
            gap: '6px',
            fontFamily: 'Inter, system-ui, sans-serif',
            fontVariantNumeric: 'tabular-nums',
          }}
        >
          <span style={{ width: 7, height: 7, borderRadius: '50%', background: statusColor, display: 'inline-block', flexShrink: 0 }} />
          <span>{bedId.replace('Ward_A_', '').replace('_', ' ')}</span>
          <span style={{ opacity: selected ? 0.75 : 0.6, fontWeight: 500 }}>· {labelText}</span>
        </div>
      </Html>
    </group>
  );
}
