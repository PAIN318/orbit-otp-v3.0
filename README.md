# Orbit OTP

## Render (backend)
Start command: `gunicorn backend.app:app`. Attach a persistent disk, or every deploy wipes accounts and balances.

- `FLASK_ENV=production`, `SECRET_KEY` (long random), `DB_PATH=/var/data/panel.db`
- `CORS_ORIGINS=https://YOUR-V3-APP.vercel.app` (your real v3 URL), `PANEL_KEY`
- `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`
- `MOCK_MODE`, `SMSPOOL_API_KEY`, `USD_TO_INR` (rupees per US dollar), `MARKUP`, `PRICE_TTL`
- Optional: `SMSPOOL_MAP_TTL` (seconds, default 3600), `SMSPOOL_SERVICE_<APP>` (service ID override, e.g. `SMSPOOL_SERVICE_GMAIL`)
- Deploy the move from 5SIM only when no orders are open: old order references don't exist at SMSPool
- Razorpay webhook: `/api/wallet/razorpay/webhook`, events `payment.captured`, `order.paid`

`MOCK_MODE` defaults to true: with live Razorpay keys, users would pay real money for fake numbers.

## Providers
With only `SMSPOOL_API_KEY`, `USD_TO_INR` and `MARKUP` set, SMSPool runs as before. To add one, set:

- `PROVIDER_<NAME>_ENABLED`, `_API_KEY`, `_BASE_URL`, `_USD_TO_INR`, `_MARKUP` (default 1.3), `_PRIORITY` (lower wins price ties, default 100), `_LABEL`
- `PROVIDER_<NAME>_TYPE`: `smspool`, `http` (default) or `your.module:Class` (a `BaseProvider` subclass with the `(id, cfg, apps, catalog)` constructor)
- Or JSON in `PROVIDERS_JSON`, or in a file named by `PROVIDERS_FILE` (re-read when it changes):
  `[{"id":"acme","base_url":"https://api.acme.example","api_key_env":"ACME_KEY","usd_to_inr":88,"markup":1.3}]`
- `QUOTE_TIMEOUT` (seconds, default 8); `MOCK_FACTOR` per provider varies mock prices
- `POST /api/admin/providers/reload` with `X-Panel-Key` reloads and health-checks (the reload applies to the worker that answers; use `PROVIDERS_FILE` to update all)

Disable a provider with `_ENABLED=false`; don't delete its config while it has open orders.

`http` contract (Bearer key, JSON): `POST /quote {country,dial_code,app}` → `{cost,rate?,in_stock?}` (cost in USD); `POST /buy {country,app,max_cost}` → `{ref,phone}` and must enforce `max_cost`; `POST /check {ref}` → `{state: PENDING|RECEIVED|EXPIRED, code?}`; `POST /cancel {ref}` → `{ok:true}`; `GET /health`.
TextVerified and JuiceSMS have their own APIs: each needs an adapter or a shim for this contract.

## Vercel (frontend)
`VITE_API_BASE_URL` (Render URL), `VITE_RAZORPAY_KEY_ID`. Never add a secret here.

## Smoke tests (MOCK_MODE=true, Razorpay test keys)
```bash
API=http://127.0.0.1:5000/api; J='Content-Type: application/json'
C='{"username":"alice","password":"password123"}'
curl -d "$C" -H "$J" $API/auth/register           # 201, balance 0
T=$(curl -s -d "$C" -H "$J" $API/auth/login | python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')
A="Authorization: Bearer $T"
curl -s $API/quote/COUNTRY_SLUG                   # slug from /catalog; note the telegram price
B='{"country":"COUNTRY_SLUG","app":"telegram","price":PRICE}'
curl -i -d "$B" -H "$J" -H "$A" $API/buy          # 402 insufficient
curl -d '{"amount":500}' -H "$J" -H "$A" $API/wallet/razorpay/order
P='{"event":"payment.captured","payload":{"payment":{"entity":{"order_id":"ORDER_ID","status":"captured","currency":"INR","amount":50000}}}}'
S=$(printf %s "$P" | openssl dgst -sha256 -hmac "$RAZORPAY_WEBHOOK_SECRET" | awk '{print $NF}')
for i in 1 2; do curl -d "$P" -H "$J" -H "X-Razorpay-Signature: $S" $API/wallet/razorpay/webhook; done
curl -H "$A" $API/me                              # 500, credited once
curl -d "$B" -H "$J" -H "$A" $API/buy             # 201, debited
curl -X POST -H "$A" $API/cancel/BUY_ID           # refunded
curl -X POST -H "$A" $API/cancel/BUY_ID           # 409, no double refund
curl -H "$A" $API/history
```
