import React, { useEffect, useMemo } from 'react';
import { Canvas } from '@react-three/fiber';
import { OrbitControls, RoundedBox } from '@react-three/drei';
import * as THREE from 'three';
import { drawPressureGrid } from './HeatmapCanvas';
import { PatientAvatar } from './WardModels';

/**
 * Miniature interactive 3D Thermal Sheet + 3D Sleeping Avatar for a single historical record.
 */
function MiniSheetBed({ snap }) {
  const canvas = useMemo(() => {
    const c = document.createElement('canvas');
    c.width = 192;
    c.height = 384;
    return c;
  }, []);

  const texture = useMemo(() => {
    const t = new THREE.CanvasTexture(canvas);
    t.colorSpace = THREE.SRGBColorSpace;
    return t;
  }, [canvas]);

  useEffect(() => {
    if (snap?.grid_16x8) {
      drawPressureGrid(canvas, snap.grid_16x8, snap.centroid_x, snap.centroid_y);
      texture.needsUpdate = true;
    }
  }, [snap, canvas, texture]);

  return (
    <group position={[0, -0.25, 0]}>
      <RoundedBox args={[1.36, 0.16, 2.38]} radius={0.04} position={[0, 0, 0]}>
        <meshStandardMaterial color="#e2e8f0" roughness={0.6} />
      </RoundedBox>
      <mesh position={[0, 0.085, 0]} rotation={[-Math.PI / 2, 0, 0]}>
        <planeGeometry args={[1.22, 2.22]} />
        <meshBasicMaterial map={texture} />
      </mesh>
      <PatientAvatar pose={snap?.pose || 'supine'} position={[0, 0.14, 0.04]} scale={0.95} />
    </group>
  );
}

export default function ThermalSheet3D({ snap, height = 135 }) {
  if (!snap?.grid_16x8) return null;
  return (
    <div style={{ width: '100%', height, borderRadius: 8, overflow: 'hidden', border: '1px solid #cbd5e1', background: '#f1f5f9' }}>
      <Canvas camera={{ position: [1.55, 1.65, 1.85], fov: 40 }}>
        <color attach="background" args={['#f1f5f9']} />
        <ambientLight intensity={0.85} />
        <directionalLight position={[3, 5, 4]} intensity={0.9} />
        <MiniSheetBed snap={snap} />
        <OrbitControls enableZoom={false} enablePan={false} />
      </Canvas>
    </div>
  );
}
