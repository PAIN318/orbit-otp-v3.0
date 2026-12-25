// src/components/ParticleDissolve.tsx
import { useEffect, useRef } from 'react'

const COLORS = ['#e6eef2', '#8fa3ad', '#ff9d42']

/** Breaks each rectangle into grains that drift up and away. */
export default function ParticleDissolve({ origins, onDone }: { origins: DOMRect[]; onDone: () => void }) {
  const ref = useRef<HTMLCanvasElement>(null)

  useEffect(() => {
    const canvas = ref.current!, g = canvas.getContext('2d')!
    const dpr = Math.min(window.devicePixelRatio, 2)
    canvas.width = innerWidth * dpr
    canvas.height = innerHeight * dpr
    g.scale(dpr, dpr)
    const grains = origins.flatMap((r) => Array.from({ length: 180 }, (_, i) => {
      const x = Math.random(), y = Math.random()
      return {
        x: r.x + x * r.width, y: r.y + y * r.height, size: 1 + Math.random() * 3, color: COLORS[i % 3],
        vx: (x - 0.5) * 90 + Math.random() * 60, vy: (y - 0.5) * 60 - Math.random() * 90,
        delay: x * 250, // erodes left to right
      }
    }))
    const start = performance.now()
    let frame = 0
    const tick = (now: number) => {
      const t = now - start
      g.clearRect(0, 0, innerWidth, innerHeight)
      for (const p of grains) {
        const age = Math.max(0, t - p.delay) / 1000
        g.globalAlpha = Math.max(0, 1 - age / 0.8)
        g.fillStyle = p.color
        g.fillRect(p.x + p.vx * age, p.y + p.vy * age - 60 * age * age, p.size, p.size)
      }
      if (t < 1100) frame = requestAnimationFrame(tick)
      else onDone()
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [])

  return <canvas ref={ref} className="shatter" aria-hidden="true" />
}
