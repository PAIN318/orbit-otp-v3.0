// src/components/OfferList.tsx
import { useState } from 'react'
import type { Offer } from '../lib/api'

type Props = {
  app: string; country: string; offers: Offer[]
  onBuy: (price: number, providerId: string) => void; onChange: () => void
}

export default function OfferList({ app, country, offers, onBuy, onChange }: Props) {
  const [choice, setChoice] = useState('')
  const [all, setAll] = useState(false)
  const sorted = [...offers].sort((a, b) => (a.price_inr ?? Infinity) - (b.price_inr ?? Infinity))
  const stocked = sorted.filter((o) => o.in_stock)
  const picked = stocked.find((o) => o.provider_id === choice) ?? stocked[0]
  const soldOut = sorted.length - stocked.length

  return (
    <article className="card offers">
      <button className="locked cta" tabIndex={-1} aria-pressed="true">{app}</button>
      <span className="cap">{country}, lowest price first</span>
      {(all ? sorted : stocked).map((o) => (
        <button key={o.provider_id} className={"offer"}
          style={o === picked ? { borderColor: 'var(--amber)' } : undefined}
          aria-pressed={o === picked} disabled={!o.in_stock} onClick={() => setChoice(o.provider_id)}>
          <span>{o.provider_name}
            <small>{!o.in_stock ? 'Sold out' : o === stocked[0] ? 'Cheapest, in stock' : 'In stock'}
              {o.eta_or_score != null && `, ${Math.round(o.eta_or_score)}% success`}</small>
          </span>
          {o.price_inr != null && <b>₹{o.price_inr}</b>}
        </button>
      ))}
      {!picked && <span className="warn">No provider has stock right now.</span>}
      {soldOut > 0 && <button onClick={() => setAll(!all)}>{all ? 'Hide' : 'Show'} sold out ({soldOut})</button>}
      {picked && <button className="cta" onClick={() => onBuy(picked.price_inr!, picked.provider_id)}>Buy for ₹{picked.price_inr}</button>}
      <button onClick={onChange}>Change app</button>
    </article>
  )
}
