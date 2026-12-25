import { useEffect, useState, type FormEvent } from 'react'
import { api, setToken, type History, type User } from '../lib/api'

export type Panel = '' | 'auth' | 'topup' | 'history'
type Props = { user: User | null; panel: Panel; setPanel: (p: Panel) => void; onUser: (u: User | null) => void }

const loadCheckout = () => new Promise<void>((ok, fail) => {
  if ((window as any).Razorpay) return ok()
  const s = document.createElement('script')
  s.src = 'https://checkout.razorpay.com/v1/checkout.js'
  s.onload = () => ok()
  s.onerror = () => { s.remove(); fail(new Error('Cannot load Razorpay')) }
  document.body.append(s)
})

export default function Account({ user, panel, setPanel, onUser }: Props) {
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const [amount, setAmount] = useState(100)
  const [data, setData] = useState<History>()

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true); setMsg('')
    try { await fn() } catch (e) { setMsg((e as Error).message) } finally { setBusy(false) }
  }
  const load = () => run(async () => { setData(await api.history()); onUser((await api.me()).user) })

  useEffect(() => {
    const out = () => { onUser(null); setPanel('auth') }
    window.addEventListener('signedout', out)
    return () => window.removeEventListener('signedout', out)
  }, [])
  useEffect(() => { setMsg(''); if (panel === 'history') load() }, [panel])

  const auth = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    const f = new FormData(e.currentTarget)
    const mode = ((e.nativeEvent as SubmitEvent).submitter as HTMLButtonElement).value
    run(async () => {
      const d = await api.auth(mode, String(f.get('u')), String(f.get('p')))
      setToken(d.token); onUser(d.user); setPanel('')
    })
  }

  const pay = () => run(async () => {
    await loadCheckout()
    const o = await api.topup(amount)
    new (window as any).Razorpay({
      key: import.meta.env.VITE_RAZORPAY_KEY_ID, name: 'Orbit OTP', currency: 'INR', ...o,
      handler: (r: object) => run(async () => {
        const d = await api.verify(r)
        onUser(d.user)
        setMsg(d.credited ? 'Balance added' : 'Payment is processing. Your balance will update shortly.')
      }),
    }).open()
  })

  const logout = () => run(async () => { await api.logout(); setToken(''); location.reload() })

  return (
    <>
      <nav className="hud">
        {user ? <>
          <span>{user.username}: ₹{user.balance_inr}</span>
          <button onClick={() => setPanel('history')}>History</button>
          <button onClick={logout}>Sign out</button>
        </> : <button onClick={() => setPanel('auth')}>Sign in</button>}
        <button className="cta" onClick={() => setPanel(user ? 'topup' : 'auth')}>Add Balance to Wallet</button>
      </nav>
      {panel && (
        <div className="veil">
          <div className="card" role="dialog" aria-modal="true">
            {panel === 'auth' && (
              <form onSubmit={auth}>
                <input name="u" placeholder="Username" aria-label="Username" autoComplete="username" required />
                <input name="p" type="password" placeholder="Password (8+ characters)" aria-label="Password"
                  autoComplete="current-password" minLength={8} required />
                <button className="cta" value="login" disabled={busy}>Sign in</button>
                <button value="register" disabled={busy}>Create account</button>
              </form>
            )}
            {panel === 'topup' && <>
              <h2>Add balance</h2>
              <div>{[100, 250, 500, 1000].map((n) => <button key={n} onClick={() => setAmount(n)}>₹{n}</button>)}</div>
              <input type="number" min={10} max={50000} value={amount} aria-label="Amount in rupees"
                onChange={(e) => setAmount(Number(e.target.value))} />
              <button className="cta" onClick={pay} disabled={busy}>Pay ₹{amount}</button>
            </>}
            {panel === 'history' && <>
              <h2>History</h2>
              {data?.orders.map((o) => (
                <p key={o.id}>{o.phone ?? 'No number'}, {o.status.toLowerCase()}{o.code && `, code ${o.code}`}
                  {o.status === 'PENDING' && <button onClick={() => run(async () => { await api.cancel(o.id); await load() })}>Cancel and refund</button>}
                </p>
              ))}
              {data?.ledger.map((t) => <small key={t.id}>{t.type} ₹{t.amount} (balance ₹{t.balance_after})</small>)}
              {data && !data.ledger.length && <p>No transactions yet. Add balance to start.</p>}
              <button onClick={load} disabled={busy}>Refresh</button>
            </>}
            <p className="warn" role="status">{busy ? 'Working…' : msg}</p>
            <button onClick={() => setPanel('')}>Close</button>
          </div>
        </div>
      )}
    </>
  )
}
