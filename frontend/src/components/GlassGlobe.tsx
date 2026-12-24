// src/components/GlassGlobe.tsx
import { useEffect, useMemo, useRef, useState } from 'react'
import { Canvas, useFrame } from '@react-three/fiber'
import { Html, OrbitControls } from '@react-three/drei'
import * as THREE from 'three'
import { geoEquirectangular, geoPath } from 'd3-geo'
import type { Country } from '../lib/api'
import { borders, matchShapes, shapeAt, type Shape } from '../lib/geo'

const toVec = (lat: number, lon: number, r: number) => {
  const a = THREE.MathUtils.degToRad(lat), o = THREE.MathUtils.degToRad(lon)
  return new THREE.Vector3(r * Math.cos(a) * Math.sin(o), r * Math.sin(a), r * Math.cos(a) * Math.cos(o))
}

const rim = {
  vertexShader: `varying vec3 n; varying vec3 v;
    void main(){ vec4 p = modelViewMatrix * vec4(position,1.);
    n = normalize(normalMatrix * normal); v = normalize(-p.xyz); gl_Position = projectionMatrix * p; }`,
  fragmentShader: `varying vec3 n; varying vec3 v;
    void main(){ float f = pow(1. - abs(dot(n,v)), 3.); gl_FragColor = vec4(.62,.85,.95,f); }`,
}

// Border lines follow the sphere, and the far side is hidden so it never shows through the glass.
const line = {
  vertexShader: `varying float f;
    void main(){ vec4 w = modelMatrix * vec4(position,1.); f = dot(normalize(w.xyz), normalize(cameraPosition - w.xyz));
    gl_Position = projectionMatrix * viewMatrix * w; }`,
  fragmentShader: `varying float f; void main(){ if (f < 0.) discard; gl_FragColor = vec4(.78,.9,.96,.3 + .6 * f); }`,
}

function Borders() {
  const positions = useMemo(() => {
    const out: number[] = []
    for (const ring of borders.coordinates) {
      for (let i = 1; i < ring.length; i++) {
        const a = toVec(ring[i - 1][1], ring[i - 1][0], 1), b = toVec(ring[i][1], ring[i][0], 1)
        const steps = Math.ceil(a.angleTo(b) / 0.05) || 1
        let from = a
        for (let k = 1; k <= steps; k++) {
          const to = a.clone().lerp(b, k / steps).normalize()
          out.push(from.x * 1.004, from.y * 1.004, from.z * 1.004, to.x * 1.004, to.y * 1.004, to.z * 1.004)
          from = to
        }
      }
    }
    return new Float32Array(out)
  }, [])
  return (
    <lineSegments>
      <bufferGeometry><bufferAttribute attach="attributes-position" args={[positions, 3]} /></bufferGeometry>
      <shaderMaterial args={[line]} transparent depthWrite={false} />
    </lineSegments>
  )
}

// Hovered and selected countries are painted onto a see-through shell just above the glass.
function Highlight({ hover, selected }: { hover: Shape | null; selected: Shape | null }) {
  const { canvas, texture } = useMemo(() => {
    const canvas = Object.assign(document.createElement('canvas'), { width: 2048, height: 1024 })
    const texture = new THREE.CanvasTexture(canvas)
    texture.colorSpace = THREE.SRGBColorSpace
    return { canvas, texture }
  }, [])
  useEffect(() => () => texture.dispose(), [texture])
  useEffect(() => {
    const ctx = canvas.getContext('2d')!
    const path = geoPath(geoEquirectangular().scale(canvas.width / (2 * Math.PI))
      .translate([canvas.width / 2, canvas.height / 2]), ctx)
    ctx.clearRect(0, 0, canvas.width, canvas.height)
    for (const [shape, color] of [[hover, '#ff9d4266'], [selected, '#ff7a1ab3']] as const) {
      if (!shape) continue
      ctx.beginPath(); path(shape); ctx.fillStyle = color; ctx.fill()
    }
    texture.needsUpdate = true
  }, [hover, selected, canvas, texture])
  return (
    <mesh rotation={[0, -Math.PI / 2, 0]}>
      <sphereGeometry args={[1.002, 96, 64]} />
      <meshBasicMaterial map={texture} transparent depthWrite={false} />
    </mesh>
  )
}

const shapeUnder = (p: THREE.Vector3) => shapeAt(
  THREE.MathUtils.radToDeg(Math.atan2(p.x, p.z)), THREE.MathUtils.radToDeg(Math.asin(p.y / p.length())))

function Rig({ target, onArrive }: { target: Country | null; onArrive: () => void }) {
  const arrived = useRef(false)
  useEffect(() => { arrived.current = false }, [target])
  useFrame(({ camera, size }, delta) => {
    const tall = size.width < size.height
    const goal = target ? (tall ? 2.8 : 2.2) : tall ? 4.8 : 3.6
    const dist = THREE.MathUtils.damp(camera.position.length(), goal, 4, delta)
    const dir = camera.position.clone().normalize()
    const aim = target && toVec(target.lat, target.lng, 1)
    if (aim) dir.lerp(aim, 1 - Math.exp(-4 * delta)).normalize()
    camera.position.copy(dir.multiplyScalar(dist))
    camera.lookAt(0, 0, 0)
    if (aim && !arrived.current && camera.position.angleTo(aim) < 0.03 && Math.abs(dist - goal) < 0.05) {
      arrived.current = true
      onArrive()
    }
  })
  return null
}

type Props = {
  countries: Country[]; target: Country | null; active: boolean
  onPick: (c: Country) => void; onArrive: () => void
}

export default function GlassGlobe({ countries, target, active, onPick, onArrive }: Props) {
  const [over, setOver] = useState<Shape | null>(null)
  const byShape = useMemo(() => matchShapes(countries), [countries])
  const hover = (over && byShape.get(over)) || null
  const selected = useMemo(() => [...byShape].find(([, c]) => c.slug === target?.slug)?.[0] ?? null, [byShape, target])
  const focus = hover ?? target
  return (
    <Canvas style={{ cursor: hover ? 'pointer' : 'grab' }} frameloop={active ? 'always' : 'never'} dpr={[1, 1.5]} camera={{ position: [3, 1.2, 1], fov: 45 }}>
      <color attach="background" args={['#101b22']} />
      <ambientLight intensity={0.7} />
      <directionalLight position={[3, 3, 4]} intensity={2.5} />
      <pointLight position={[-2, -1, 2]} color="#ff9d42" intensity={8} />
      <mesh>
        <sphereGeometry args={[0.96, 24, 16]} />
        <meshBasicMaterial color="#44616f" wireframe />
      </mesh>
      <mesh
        onClick={(e) => {
          const shape = e.delta < 6 ? shapeUnder(e.point) : null
          const c = shape && byShape.get(shape)
          if (c) onPick(c)
        }}
        onPointerMove={(e) => setOver(shapeUnder(e.point))}
        onPointerOut={() => setOver(null)}>
        <sphereGeometry args={[1, 48, 48]} />
        <meshPhysicalMaterial color="#cfe6ee" transmission={1} thickness={0.5} roughness={0.06} ior={1.45} />
      </mesh>
      <mesh scale={1.015}>
        <sphereGeometry args={[1, 48, 48]} />
        <shaderMaterial args={[rim]} transparent depthWrite={false} blending={THREE.AdditiveBlending} />
      </mesh>
      {[[1.35, 0, 0], [1.8, 0.4, 0]].map((r, i) => (
        <mesh key={i} rotation={r as [number, number, number]}>
          <torusGeometry args={[1.25 + i * 0.12, 0.002, 6, 128]} />
          <meshBasicMaterial color="#8fa3ad" />
        </mesh>
      ))}
      <Borders />
      <Highlight hover={hover ? over : null} selected={selected} />
      {focus && (
        <group position={toVec(focus.lat, focus.lng, 1.015)}>
          <Html center zIndexRange={[5, 0]} style={{ pointerEvents: 'none' }}><span className="pin">{focus.name}</span></Html>
        </group>
      )}
      <OrbitControls enabled={!target} autoRotate={!target && !hover} autoRotateSpeed={0.6} enablePan={false} enableZoom={false} />
      <Rig target={target} onArrive={onArrive} />
    </Canvas>
  )
}
