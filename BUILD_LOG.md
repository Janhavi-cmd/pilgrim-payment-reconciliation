# BUILD_LOG: Payment reconciliation (Track 02)

## 1. The problem, in my words, and who I built for
A finance person at a D2C company has to match store orders, two payment gateways (Razorpay, Cashfree), COD cash from couriers and a bank statement. They never agree, and it is hard to say which rupees are missing or why. I built this for that person. They open one page, see every exception with its evidence and amount, and download `exceptions.csv`. Live gateway webhooks are stored safely, so duplicates and forged messages do not corrupt data.

## 2. How it works
```
 CSV exports (orders, gateways, settlements, COD, refunds, chargebacks, bank)
        |  app/normalize.py   -> integer paise, IST, one common format
        v
 app/rules.py  ->  app/reconcile.py  ->  output/exceptions.csv
                                                |
 Gateway --signed POST--> /webhooks/payments --> events table
                          (HMAC on raw body,          |
                           event_id = primary key)    v
                                              Dashboard GET /
```
- Batch side: `python -m app.reconcile <data folder>` loads the files, applies the rules and writes the CSV.
- Live side: `app/main.py` (FastAPI) checks the HMAC-SHA256 signature of the raw body, then stores the event. Bad signature gives 401, malformed gives 400, duplicate gives 200 and is ignored.
- Database: SQLite locally, Postgres when `DATABASE_URL` is set. Secrets are in environment variables.

## 3. Key decisions
| Decision | Other option | Why |
|---|---|---|
| Money as integer paise | float rupees | Floats cause rounding errors, and the two gateways use different units. |
| Signature on raw bytes | verify parsed JSON | Rebuilding JSON changes the bytes and breaks the HMAC. |
| `event_id` as primary key | check, then insert | The database itself blocks duplicates. |
| Keep every event | overwrite latest | A late event cannot overwrite newer information. |
| Period and cut-off dates from the data | hard-code Nov 2026 | Meant to work for a different month without code changes. |
| Evidence text on each exception | only type and amount | Finance can act without investigating again. |

## 4. Cases handled
Duplicate capture, paid in store without payment, payment for unknown order, amount mismatch, captured but not settled, settlement line without payment, batch missing from bank, bank amount different, COD short, COD not remitted after 10 days, failed refunds, disputes dated after the data ends, forged webhook, duplicate and out-of-order webhooks.

Cases the brief did not mention (found during AI-assisted analysis):
1. The Razorpay export is cut at UTC month boundaries, so the first 5.5 hours of 1 Nov IST are missing. 22 orders looked paid without payment, but 22 settlement lines match the same total of Rs 23,785.95.
2. 173 delivered COD orders have no remittance, but only 10 are past the 10-day deadline.
3. One Razorpay payout (UTR231010945975, Rs 79,720.43) has no bank credit, and another batch is Rs 250 short.
4. Two disputes are dated after the data cut-off.

## 5. What did not work and what was corrected
- The first version of the rules flagged 27 orders as paid without payment. While checking the data with AI, 22 turned out to be false alarms from the UTC boundary.
- A merge between payments and orders created duplicate `gateway` columns and crashed the amount rule. It was fixed by merging only the needed columns.
- The first COD count of 173 was misleading until the 10-day window was applied.
- Sending all webhook events to the deployed app was too slow for testing, so I used smaller runs with `--limit`.
- The first dashboard looked too plain, so I asked for a new design with search and filtering.

## 6. Missing or fragile, and next steps
- No upload-and-reconcile screen yet. The dashboard shows the saved exceptions file.
- Live webhook data is not yet matched with orders and settlement files.
- Out-of-order detection compares timestamp text, so times should be converted to UTC first.
- No login and no automated tests beyond `tests/smoke.py`.
- The webhook handler opens a new database connection per request. Connection pooling is needed.

## 7. Running cost
Render free web service and Neon free Postgres: Rs 0 per month.

## 8. Required output
`output/exceptions.csv`, created by `python -m app.reconcile`.

## AI tools used
- Claude: data analysis, loaders, matching rules, debugging, dashboard design and drafting this log.
- TOOL_NAME: generated `app/main.py`.