// src/lib/geo.ts: country shapes for the globe
import { geoBounds, geoContains } from 'd3-geo'
import { feature, mesh } from 'topojson-client'
import type { GeometryCollection, Topology } from 'topojson-specification'
import atlas from 'world-atlas/countries-50m.json'
import type { Country } from './api'

const topo = atlas as unknown as Topology<{ countries: GeometryCollection<{ name: string }> }>
export const shapes = feature(topo, topo.objects.countries).features
export const borders = mesh(topo, topo.objects.countries)
export type Shape = (typeof shapes)[number]
const bounds = new Map(shapes.map((s) => [s, geoBounds(s)]))

const norm = (s: string) => s.normalize('NFKD').replace(/&/g, 'and').toLowerCase().replace(/[^a-z0-9]/g, '')

// map name -> catalog slug, where the spellings differ
const ALIASES: Record<string, string> = {
  antiguaandbarb: 'antiguaandbarbuda', bosniaandherz: 'bih', caboverde: 'capeverde',
  centralafricanrep: 'centralafricanrepublic', demrepcongo: 'drcongo', dominicanrep: 'dominicana',
  eqguinea: 'equatorialguinea', macao: 'macau', marshallis: 'marshallislands', macedonia: 'northmacedonia',
  solomonis: 'solomonislands', ssudan: 'southsudan', saintlucia: 'stlucia',
  stvinandgren: 'stvincentandgrenadines', unitedstatesofamerica: 'usa', vatican: 'vaticancity',
}

export function matchShapes(countries: Country[]) {
  const byKey = new Map<string, Country>()
  countries.forEach((c) => { byKey.set(norm(c.name), c); byKey.set(c.slug, c) })
  const found = new Map<Shape, Country>()
  shapes.forEach((s) => {
    const key = norm(s.properties.name)
    const country = byKey.get(ALIASES[key] ?? key)
    if (country) found.set(s, country)
  })
  return found
}

export function shapeAt(lng: number, lat: number) {
  return shapes.find((s) => {
    const [[w, so], [e, n]] = bounds.get(s)!
    const inLng = w <= e ? lng >= w && lng <= e : lng >= w || lng <= e // crosses 180°
    return lat >= so && lat <= n && inLng && geoContains(s, [lng, lat])
  }) ?? null
}
