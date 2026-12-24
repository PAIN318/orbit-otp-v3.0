// src/components/GlassGlobe.tsx
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Canvas, useFrame } from '@react-three/fiber'
import { Html, OrbitControls } from '@react-three/drei'
import * as THREE from 'three'
import type { Country } from '../lib/api'

const GEOJSON_URL =
  'https://cdn.jsdelivr.net/npm/world-atlas@2/countries-110m.json'

const toVec = (lat: number, lon: number, r: number) => {
  const a = THREE.MathUtils.degToRad(lat)
  const o = THREE.MathUtils.degToRad(lon)
  return new THREE.Vector3(
    r * Math.cos(a) * Math.sin(o),
    r * Math.sin(a),
    r * Math.cos(a) * Math.cos(o),
  )
}

const rim = {
  vertexShader: `varying vec3 n; varying vec3 v;
    void main(){ vec4 p = modelViewMatrix * vec4(position,1.);
    n = normalize(normalMatrix * normal); v = normalize(-p.xyz); gl_Position = projectionMatrix * p; }`,
  fragmentShader: `varying vec3 n; varying vec3 v;
    void main(){ float f = pow(1. - abs(dot(n,v)), 3.); gl_FragColor = vec4(.55,.88,.98,f); }`,
}

// Minimal TopoJSON -> GeoJSON ring decoder so we don't need an extra npm package.
function topoToRings(topo: any): number[][][] {
  const obj = topo?.objects?.countries
  if (!obj || !Array.isArray(topo?.arcs)) return []
  const { scale = [1, 1], translate = [0, 0] } = topo.transform ?? {}

  const decodeArc = (arcIndex: number) => {
    const rev = arcIndex < 0
    const arc = topo.arcs[rev ? ~arcIndex : arcIndex]
    const pts: [number, number][] = []
    let x = 0, y = 0
    for (const [dx, dy] of arc) {
      x += dx; y += dy
      pts.push([x * scale[0] + translate[0], y * scale[1] + translate[1]])
    }
    if (rev) pts.reverse()
    return pts
  }

  const rings: number[][][] = []
  const walkRing = (arcs: number[]) => {
    const coords: number[][] = []
    for (const idx of arcs) {
      const seg = decodeArc(idx)
      for (let i = 0; i < seg.length; i++) {
        if (i === 0 && coords.length) continue
        coords.push(seg[i])
      }
    }
    if (coords.length > 1) rings.push(coords)
  }

  const walkGeom = (g: any) => {
    if (!g) return
    if (g.type === 'Polygon') g.arcs.forEach(walkRing)
    else if (g.type === 'MultiPolygon') g.arcs.forEach((poly: number[][]) => poly.forEach(walkRing))
    else if (g.type === 'GeometryCollection') g.geometries.forEach(walkGeom)
  }

  walkGeom(obj)
  return rings
}

function CountryBorders() {
  const geometry = useMemo(() => new THREE.BufferGeometry(), [])

  useEffect(() => {
    let alive = true
    fetch(GEOJSON_URL)
      .then((r) => r.json())
      .then((topo) => {
        if (!alive) return
        const rings = topoToRings(topo)
        const positions: number[] = []
        const radius = 1.005

        for (const ring of rings) {
          for (let i = 0; i < ring.length - 1; i++) {
            const [lon1, lat1] = ring[i]
            const [lon2, lat2] = ring[i + 1]
            // Skip antimeridian wrap segments
            if (Math.abs(lon1 - lon2) > 120) continue
            const p1 = toVec(lat1, lon1, radius)
            const p2 = toVec(lat2, lon2, radius)
            positions.push(p1.x, p1.y, p1.z, p2.x, p2.y, p2.z)
          }
        }
        geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3))
        geometry.computeBoundingSphere()
      })
      .catch(() => {})

    return () => {
      alive = false
      geometry.dispose()
    }
  }, [geometry])

  return (
    <lineSegments geometry={geometry}>
      <lineBasicMaterial color="#7fd1e8" transparent opacity={0.42} />
    </lineSegments>
  )
}

function Pins({ countries, hoverSlug, targetSlug }: {
  countries: Country[]; hoverSlug?: string; targetSlug?: string
}) {
  const ref = useRef<THREE.InstancedMesh>(null)
  const color = useMemo(() => new THREE.Color(), [])

  useLayoutEffect(() => {
    const mesh = ref.current
    if (!mesh) return
    const m = new THREE.Matrix4()
    const q = new THREE.Quaternion()
    const s = new THREE.Vector3()
    countries.forEach((c, i) => {
      const active = c.slug === targetSlug || c.slug === hoverSlug
      const scale = active ? 1.8 : 1
      s.set(scale, scale, scale)
      m.compose(toVec(c.lat, c.lng, 1.012), q, s)
      mesh.setMatrixAt(i, m)
      color.set(c.slug === targetSlug ? '#ffb35c' : c.slug === hoverSlug ? '#ffd18c' : '#ff7a1a')
      mesh.setColorAt(i, color)
    })
    mesh.instanceMatrix.needsUpdate = true
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true
  }, [countries, hoverSlug, targetSlug, color])

  return (
    <instancedMesh ref={ref} args={[undefined, undefined, countries.length]}>
      <sphereGeometry args={[0.012, 8, 8]} />
      <meshBasicMaterial color="#ffffff" toneMapped={false} />
    </instancedMesh>
  )
}

function Beacon({ focus }: { focus: Country }) {
  const ringRef = useRef<THREE.Mesh>(null)
  const pos = useMemo(() => toVec(focus.lat, focus.lng, 1.016), [focus])
  const quat = useMemo(() => {
    const normal = pos.clone().normalize()
    return new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 0, 1), normal)
  }, [pos])

  useFrame(({ clock }) => {
    if (!ringRef.current) return
    const t = (clock.getElapsedTime() * 1.4) % 1
    const sc = 1 + t * 2.2
    ringRef.current.scale.set(sc, sc, 1)
    const mat = ringRef.current.material as THREE.MeshBasicMaterial
    mat.opacity = (1 - t) * 0.75
  })

  return (
    <group position={pos} quaternion={quat}>
      <mesh>
        <sphereGeometry args={[0.024, 12, 12]} />
        <meshBasicMaterial color="#ff9d42" />
      </mesh>
      <mesh ref={ringRef}>
        <ringGeometry args={[0.032, 0.044, 24]} />
        <meshBasicMaterial color="#ffb35c" transparent opacity={0.7} side={THREE.DoubleSide} depthWrite={false} />
      </mesh>
    </group>
  )
}

// A tap picks the closest country within 11 degrees, so pins near borders are easy to hit.
function nearest(countries: Country[], point: THREE.Vector3) {
  const dir = point.clone().normalize()
  let best: Country | null = null
  let score = Math.cos(THREE.MathUtils.degToRad(11))
  for (const c of countries) {
    const d = dir.dot(toVec(c.lat, c.lng, 1))
    if (d > score) { score = d; best = c }
  }
  return best
}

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
  const [hover, setHover] = useState<Country | null>(null)
  const focus = target ?? hover

  return (
    <Canvas frameloop={active ? 'always' : 'never'} dpr={[1, 1.5]} camera={{ position: [3, 1.2, 1], fov: 45 }}>
      <color attach="background" args={['#0c151c']} />
      <ambientLight intensity={0.75} />
      <directionalLight position={[3, 3, 4]} intensity={2.4} />
      <pointLight position={[-2, -1, 2]} color="#ff9d42" intensity={8} />

      {/* Subtle latitude/longitude graticule */}
      <mesh>
        <sphereGeometry args={[0.985, 24, 16]} />
        <meshBasicMaterial color="#2b4552" wireframe transparent opacity={0.28} />
      </mesh>

      {/* Glass sphere */}
      <mesh
        onClick={(e) => {
          e.stopPropagation()
          const c = e.delta < 6 && nearest(countries, e.point)
          if (c) onPick(c)
        }}
        onPointerMove={(e) => {
          e.stopPropagation()
          setHover(nearest(countries, e.point))
        }}
        onPointerOut={() => setHover(null)}
      >
        <sphereGeometry args={[1, 48, 48]} />
        <meshPhysicalMaterial
          color="#b9dce8"
          transmission={0.92}
          opacity={1}
          transparent
          thickness={0.45}
          roughness={0.08}
          ior={1.45}
        />
      </mesh>

      {/* Real country borders */}
      <CountryBorders />

      {/* Atmosphere rim */}
      <mesh scale={1.018}>
        <sphereGeometry args={[1, 48, 48]} />
        <shaderMaterial args={[rim]} transparent depthWrite={false} blending={THREE.AdditiveBlending} />
      </mesh>

      {/* Orbital rings */}
      {[[1.35, 0, 0], [1.8, 0.4, 0]].map((r, i) => (
        <mesh key={i} rotation={r as [number, number, number]}>
          <torusGeometry args={[1.25 + i * 0.12, 0.002, 6, 128]} />
          <meshBasicMaterial color="#6e8d9c" transparent opacity={0.65} />
        </mesh>
      ))}

      {countries.length > 0 && (
        <Pins key={countries.length} countries={countries} hoverSlug={hover?.slug} targetSlug={target?.slug} />
      )}

      {focus && (
        <>
          <Beacon focus={focus} />
          {!target && (
            <Html position={toVec(focus.lat, focus.lng, 1.03)} center zIndexRange={[5, 0]}>
              <span className="pin">{focus.name} {focus.dial_code}</span>
            </Html>
          )}
        </>
      )}

      <OrbitControls
        enabled={!target}
        autoRotate={!target && !hover}
        autoRotateSpeed={0.5}
        enablePan={false}
        enableZoom={false}
      />
      <Rig target={target} onArrive={onArrive} />
    </Canvas>
  )
}
