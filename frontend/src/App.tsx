// src/App.tsx
import { lazy, useEffect, useRef, useState } from 'react'
import { api, type Country, type Order, type Quotes, type User } from './lib/api'
import LazyGate from './components/LazyGate'
import ScrollIntro from './components/ScrollIntro'
import GalaxyMenu from './components/GalaxyMenu'
import GlassShatter, { type Point } from './components/GlassShatter'
import CountrySearch from './components/CountrySearch'
import OrderPanel from './components/OrderPanel'
import Account, { type Panel } from './components/Account'

const GlassGlobe = lazy(() => import('./components/GlassGlobe'))
type Phase = 'intro' | 'globe' | 'zoomed' | 'galaxy' | 'shatter' | 'order'
const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches

export default function App() {
  const [phase, setPhase] = useState<Phase>('intro')
  const [countries, setCountries] = useState<Country[]>([])
  const [user, setUser] = useState<User | null>(null)
  const [panel, setPanel] = useState<Panel>('')
  const setBalance = (n: number) => setUser((u) => u && { ...u, balance_inr: n })
  const [country, setCountry] = useState<Country | null>(null)
  const [picked, setPicked] = useState('')
  const [origins, setOrigins] = useState<Point[]>([])
  const [order, setOrder] = useState<Order | null>(null)
  const [note, setNote] = useState('')

  const [mock, setMock] = useState(false)
  const [quotes, setQuotes] = useState<Quotes | null>(null)

  // Only the newest selection may write quotes.
  const activeSlug = useRef('')
  const loadQuote = (slug: string) =>
    api.quote(slug).then((q) => { if (activeSlug.current === slug) setQuotes(q) })

  useEffect(() => {
    const slug = country?.slug ?? ''
    activeSlug.current = slug
    setQuotes(null)
    if (slug) loadQuote(slug).catch((e) => { if (activeSlug.current === slug) setNote(e.message) })
  }, [country])

  useEffect(() => {
    api.me().then((d) => setUser(d.user)).catch(() => {})
    api.catalog()
      .then((d) => { setCountries(d.countries); setMock(d.mock) })
      .catch(() => setNote('Cannot reach the server. Check that the backend is running, then reload.'))
  }, [])

  const busy = phase === 'shatter' || phase === 'order'

  const pickCountry = (c: Country) => {
    if (busy) return
    setNote('')
    if (c.slug === country?.slug) return
    setCountry(c)
    setPhase(still ? 'galaxy' : 'zoomed')
  }

  const pickApp = async (app: string, price: number, others: Point[]) => {
    if (phase !== 'galaxy' || !country) return
    if (!user) return setPanel('auth')
    if (user.balance_inr < price) return setPanel('topup')
    setPicked(app); setOrigins(others); setOrder(null); setNote('')
    setPhase(still ? 'order' : 'shatter')
    try {
      const o = await api.buy(country.slug, app, price)
      setOrder(o); setBalance(o.balance)
    } catch (e) {
      setNote((e as Error).message); setPicked(''); setPhase('galaxy')
      loadQuote(country.slug).catch(() => {})
    }
  }

  const reset = () => { setCountry(null); setPicked(''); setOrder(null); setPhase('globe') }

  return (
    <main>
      <span className="tele">Orbit OTP</span>
      <Account user={user} panel={panel} setPanel={setPanel} onUser={setUser} />
      <ScrollIntro still={still} />
      <section className="stage" aria-label="Choose a country">
        {!busy && <CountrySearch countries={countries} selected={country} showPrice={mock} onPick={pickCountry} />}
        {!still && (
          <LazyGate poster={<div className="poster" />}
            onSeen={() => setPhase((p) => (p === 'intro' ? 'globe' : p))}>
            {(active) => (
              <GlassGlobe countries={countries} target={country} active={active}
                onPick={pickCountry} onArrive={() => setPhase((p) => (p === 'zoomed' ? 'galaxy' : p))} />
            )}
          </LazyGate>
        )}
        <div className="rings" aria-hidden="true" />
        {country && (phase === 'galaxy' || phase === 'shatter') && (
          <GalaxyMenu country={country} quotes={quotes} picked={picked} onPick={pickApp} onBack={reset} />
        )}
        {phase === 'shatter' && <GlassShatter origins={origins} onDone={() => setPhase('order')} />}
        {phase === 'order' && country && (order ? (
          <OrderPanel key={order.id} title={`${picked} in ${country.name}`} initial={order}
            onBalance={setBalance} onClose={reset} />
        ) : <p className="card">Requesting a number…</p>)}
        <p className="note" role="status">{note}</p>
      </section>
    </main>
  )
}
