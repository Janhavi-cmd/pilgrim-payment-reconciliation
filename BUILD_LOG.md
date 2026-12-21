# BUILD_LOG: Payment reconciliation (Track 02)

> Draft. Lines marked **[FILL]** need your own words or a real number before you submit.

## 1. The problem, in my words, and who I built for
A finance person at a D2C company closes the month by hand: store orders, two payment gateways
(Razorpay, Cashfree), COD cash from couriers and a bank statement never agree, and nobody can
say which rupees are missing or why. I built this for that person. They open one page, see every
exception with the evidence for it and the rupee amount, and download `exceptions.csv`.
Gateway webhooks arrive live and are stored safely, so duplicates and forgeries cannot corrupt data.

## 2. How it works
```
 CSV exports (orders, 2 gateways, settlements, COD, refunds, chargebacks, bank)
        |  app/normalize.py   -> integer paise, IST, one shape per concept
        v
 app/rules.py  (one function per problem type)  -> app/reconcile.py -> output/exceptions.csv
                                                                           |
 Gateway --signed POST--> /webhooks/payments --> events table (SQLite local / Postgres deployed)
                          (HMAC on raw body,          |
                           event_id = PRIMARY KEY)    v
                                              Dashboard  GET /   (live feed + exceptions)
```
- **Batch side:** `python -m app.reconcile <data folder>` loads every file, applies the rules, writes the CSV.
- **Live side:** `app/main.py` (FastAPI) verifies the HMAC-SHA256 signature of the *raw* body, then stores the event.
  Bad signature -> 401, malformed -> 400, duplicate -> 200 (ignored), so the sender stops retrying.
- **Database:** SQLite locally, Postgres when `DATABASE_URL` is set. Secrets only in environment variables.

## 3. Key decisions
| Decision | Options | Why |
|---|---|---|
| Money as integer paise | float rupees / Decimal | Floats drift; Razorpay is in paise and Cashfree in rupees, so one unit removes a whole class of bugs. |
| Signature on raw bytes | verify parsed JSON | Re-serialising JSON changes the bytes and breaks the HMAC; verify first, parse later. |
| Idempotency via `event_id` PRIMARY KEY | check-then-insert | The database enforces it even under concurrent redelivery. |
| Keep every event, derive state from event time | overwrite latest | Late events cannot overwrite newer facts; out-of-order arrivals are flagged. |
| Period and cut-off dates derived from the data | hard-code Nov 2026 | A different month must work without code changes. |
| Each exception carries evidence text | just a type + amount | Finance can act on it without re-investigating. |

## 4. Cases handled (including ones the brief did not mention)
Duplicate capture (customer charged twice) - paid in store but no payment - payment for an unknown order -
amount differs from order total - captured but never settled - settlement line with no payment record -
settlement batch missing from bank - bank amount differs from batch - bank credit with no batch -
COD short remitted - COD not remitted after 10 days - COD batch vs bank - failed refunds - disputes never
deducted / won but deducted / dated after the data ends - forged webhook (401) - duplicate and out-of-order webhooks.

**Found myself:**
1. **UTC month boundary.** Razorpay's export is cut at UTC midnight, so the first 5h30m of 1 Nov IST is missing.
   22 orders looked "paid with no payment", but each had a matching settlement line, so they are the same
   Rs 23,785.95 on both sides. They are labelled `OUTSIDE_EXPORT_WINDOW` / `SETTLEMENT_NO_PAYMENT` instead of being reported as lost money.
2. **COD is mostly "in transit", not missing.** 173 delivered COD orders have no remittance, but only 10 are past the 10-day deadline.
3. **A whole Razorpay payout (UTR231010945975, Rs 79,720.43) never reached the bank**, while a different batch is Rs 250 short.
4. Two disputes are dated after the data cut-off and are flagged as suspect.

## 5. What didn't work / where I corrected the AI
- First version flagged 27 orders as "paid, no payment"; 22 were false alarms (the UTC boundary above). **[FILL: add what you noticed and when]**
- A merge between payments and orders produced duplicate `gateway` columns and crashed the amount-mismatch rule (`gateway_x`); fixed by merging only the columns needed.
- First COD count (173) was misleading until the 10-day window was applied.
- **[FILL: add anything else you personally caught, e.g. in `main.py`]**

## 6. Missing or fragile / next steps
- The dashboard shows `exceptions.csv` generated at build time; there is no upload-and-reconcile screen yet.
- Webhook events are not yet cross-checked against the store orders and exports (live vs batch).
- Out-of-order detection compares ISO timestamp strings; fine while all events use one offset, should normalise to UTC.
- No login; the dashboard is public demo data. No automated test suite beyond `tests/smoke.py`.
- Next: upload screen, tie-out panel (expected = received + in transit + exceptions), proper tests, UTC normalisation.

## 7. Running cost
Render free web service + Neon free Postgres: Rs 0 per month. No paid APIs. **[FILL if different]**

## 8. Required outputs
`output/exceptions.csv` (generated by `python -m app.reconcile`).

## AI tools used
Claude (explaining the data, writing the loaders and rules, debugging). **[FILL: name the tool that generated `app/main.py` and what you changed]**
