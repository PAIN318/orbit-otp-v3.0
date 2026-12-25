const BASE = (import.meta.env.VITE_API_BASE_URL ?? 'http://127.0.0.1:5000').replace(/\/$/, '')

export type Country = {
  slug: string; name: string; dial_code: string; lat: number; lng: number
  success_rate: number; mock_price_inr: number
}
export type Offer = {
  provider_id: string; provider_name: string; price_inr: number | null
  in_stock: boolean; eta_or_score: number | null
}
export type Quotes = Record<string, { price: number; in_stock: boolean; success_rate: number | null; offers: Offer[] }>
export type Order = {
  id: string; phone: string; price: number; code: string | null; balance: number
  status: 'PENDING' | 'RECEIVED' | 'CANCELLING' | 'CANCELLED' | 'EXPIRED'
}
export type User = { username: string; balance_inr: number }
export type History = {
  ledger: { id: number; type: string; amount: number; balance_after: number }[]
  orders: { id: string; phone: string | null; price: number; status: string; code: string | null }[]
}

export const setToken = (t: string) => t ? localStorage.setItem('token', t) : localStorage.removeItem('token')

async function call<T>(path: string, body?: object, method = body ? 'POST' : 'GET'): Promise<T> {
  const token = localStorage.getItem('token')
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (token) headers.Authorization = `Bearer ${token}`
  const res = await fetch(`${BASE}/api${path}`, {
    method, headers, credentials: 'include', cache: 'no-store', body: body && JSON.stringify(body),
  }).catch(() => { throw new Error('Cannot reach the server. Try again.') })
  const data = await res.json().catch(() => ({}))
  if (res.status === 401 && token && !path.startsWith('/auth')) {
    setToken('')
    window.dispatchEvent(new Event('signedout'))
  }
  if (!res.ok) throw new Error(data.error ?? 'Request failed')
  return data
}

export const api = {
  auth: (mode: string, username: string, password: string) =>
    call<{ token: string; user: User }>(`/auth/${mode}`, { username, password }),
  logout: () => call('/auth/logout', undefined, 'POST'),
  me: () => call<{ user: User }>('/me'),
  history: () => call<History>('/history'),
  topup: (amount: number) => call<{ order_id: string; amount: number }>('/wallet/razorpay/order', { amount }),
  verify: (payment: object) => call<{ credited: boolean; user: User }>('/wallet/razorpay/verify', payment),
  catalog: () => call<{ countries: Country[]; mock: boolean }>('/catalog'),
  quote: (slug: string) => call<Quotes>(`/quote/${slug}`),
  buy: (country: string, app: string, price: number, provider_id: string) =>
    call<Order>('/buy', { country, app, price, provider_id }),
  status: (id: string) => call<Order>(`/status/${id}`),
  cancel: (id: string) => call<Order>(`/cancel/${id}`, undefined, 'POST'),
}
