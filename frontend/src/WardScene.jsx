import React, { useEffect, useRef } from 'react';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import { OrbitControls } from '@react-three/drei';
import * as THREE from 'three';
import { DetailedHospitalBed, DetailedNurseStation, NurseAvatar } from './WardModels';

const BED_POSITIONS = {
  Ward_A_Bed_01: [-3.8, 0, -2.6],
  Ward_A_Bed_02: [0.2, 0, -2.6],
  Ward_A_Bed_03: [4.2, 0, -2.6],
  Ward_A_Bed_04: [-3.8, 0, 2.6],
  Ward_A_Bed_05: [0.2, 0, 2.6],
  Ward_A_Bed_06: [4.2, 0, 2.6],
};
const BED_ENTRIES = Object.entries(BED_POSITIONS);

function CameraRig({ selectedBed, controlsRef }) {
  const { camera } = useThree();
  const targetPos = useRef(new THREE.Vector3(0, 0.3, 0));
  const camPos = useRef(new THREE.Vector3(0, 9.0, 11.2));

  useEffect(() => {
    if (selectedBed && BED_POSITIONS[selectedBed]) {
      const [bx, , bz] = BED_POSITIONS[selectedBed];
      targetPos.current.set(bx, 0.55, bz);
      camPos.current.set(bx + 2.3, 3.6, bz + 3.5);
    } else {
      targetPos.current.set(0, 0.3, 0);
      camPos.current.set(0, 9.0, 11.2);
    }
  }, [selectedBed]);

  useFrame((_, delta) => {
    const step = Math.min(1, delta * 4.5);
    camera.position.lerp(camPos.current, step);
    if (controlsRef.current) {
      controlsRef.current.target.lerp(targetPos.current, step);
      controlsRef.current.update();
    }
  });

  return null;
}

export default function WardScene({ beds, selectedBed, onSelectBed, previewSnapshot, nurseTargetBed }) {
  const controlsRef = useRef();

  return (
    <Canvas shadows camera={{ position: [0, 9.0, 11.2], fov: 44 }} style={{ width: '100%', height: '100%' }}>
      <color attach="background" args={['#F8FAFC']} />
      <ambientLight intensity={0.78} />
      <directionalLight position={[6, 12, 8]} intensity={1.0} castShadow shadow-mapSize={[1024, 1024]} />

      {/* Dollhouse Clinical Floor */}
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0, 0]} receiveShadow onClick={() => onSelectBed(null)}>
        <planeGeometry args={[16.5, 10.8]} />
        <meshStandardMaterial color="#f8fafc" roughness={0.85} />
      </mesh>
      <gridHelper args={[16.5, 16, '#cbd5e1', '#e2e8f0']} position={[0, 0.005, 0]} />

      {/* Cutaway Back Headwall */}
      <mesh position={[0, 1.0, -5.2]} receiveShadow>
        <boxGeometry args={[16.5, 2.0, 0.18]} />
        <meshStandardMaterial color="#e2e8f0" />
      </mesh>

      {/* Detailed Nurse Station & Walking Nurse Avatar */}
      <DetailedNurseStation />
      <NurseAvatar targetBedId={nurseTargetBed} bedPositions={BED_POSITIONS} />

      {/* 6 Detailed Ward Beds with Articulated Patient Avatars */}
      {BED_ENTRIES.map(([bedId, pos]) => (
        <DetailedHospitalBed
          key={bedId}
          bedId={bedId}
          data={beds[bedId]}
          position={pos}
          selected={selectedBed === bedId}
          onSelect={onSelectBed}
          previewSnapshot={selectedBed === bedId ? previewSnapshot : null}
        />
      ))}

      <CameraRig selectedBed={selectedBed} controlsRef={controlsRef} />
      <OrbitControls
        ref={controlsRef}
        enableDamping
        minDistance={3.0}
        maxDistance={17.0}
        minPolarAngle={0.25}
        maxPolarAngle={Math.PI / 2.25}
      />
    </Canvas>
  );
}
