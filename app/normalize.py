from decimal import Decimal
import pandas as pd

IST = "Asia/Kolkata"


def rupees_to_paise(series):
    """'3237.30' -> 323730. Goes through Decimal so float errors can't happen."""
    return series.astype(str).str.strip().map(lambda x: int(round(Decimal(x) * 100)))


def _read(path):
    # dtype=str keeps ids intact and lets us control numeric parsing
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def load_orders(path):
    df = _read(path)
    for c in ("subtotal", "discount", "shipping", "total"):
        df[c + "_p"] = rupees_to_paise(df[c])
    df["created_at"] = pd.to_datetime(df["created_at"]).dt.tz_convert(IST)
    df["delivered_at"] = pd.to_datetime(df["delivered_at"].replace("", None), errors="coerce").dt.tz_convert(IST)
    return df


def load_payments(razorpay_path, cashfree_path):
    """Both gateways -> one table."""
    rz = _read(razorpay_path)
    rz_out = pd.DataFrame({
        "gateway": "razorpay",
        "payment_id": rz["id"],
        "order_id": rz["order_receipt"],
        "amount_p": rz["amount"].astype(int),            
        "captured": rz["status"] == "captured",
        "fee_p": rz["fee"].astype(int),
        "tax_p": rz["tax"].astype(int),
        "method": rz["method"],
        "ts": pd.to_datetime(rz["created_at"].astype(int), unit="s", utc=True).dt.tz_convert(IST),
    })
    cf = _read(cashfree_path)
    cf_out = pd.DataFrame({
        "gateway": "cashfree",
        "payment_id": cf["cf_payment_id"],
        "order_id": cf["order_id"],
        "amount_p": rupees_to_paise(cf["payment_amount"]),  
        "captured": cf["payment_status"] == "SUCCESS",
        "fee_p": rupees_to_paise(cf["service_charge"]),
        "tax_p": rupees_to_paise(cf["service_tax"]),
        "method": cf["payment_group"],
        "ts": pd.to_datetime(cf["payment_time"], format="%d-%m-%Y %H:%M:%S").dt.tz_localize(IST),
    })
    return pd.concat([rz_out, cf_out], ignore_index=True)


def load_settlements(razorpay_path, cashfree_path):
    """One row per settled item. net_p = what reaches the bank."""
    rz = _read(razorpay_path)
    a, f, t = (rz[c].astype(int) for c in ("amount", "fee", "tax"))
    rz_out = pd.DataFrame({
        "gateway": "razorpay", "settlement_id": rz["settlement_id"], "type": rz["type"].str.lower(),
        "entity_id": rz["entity_id"], "amount_p": a, "fee_p": f, "tax_p": t, "net_p": a - f - t,
        "settled_on": pd.to_datetime(rz["settled_on"]).dt.tz_localize(IST), "utr": rz["utr"],
    })
    cf = _read(cashfree_path)
    a, f, t = (rupees_to_paise(cf[c]) for c in ("amount", "service_charge", "service_tax"))
    sign = cf["transfer_type"].map({"PAYMENT": 1}).fillna(-1).astype(int)  # REFUND/ADJUSTMENT deduct
    a = a.abs() * sign
    cf_out = pd.DataFrame({
        "gateway": "cashfree", "settlement_id": cf["settlement_id"], "type": cf["transfer_type"].str.lower(),
        "entity_id": cf["reference_id"], "amount_p": a, "fee_p": f, "tax_p": t, "net_p": a - f - t,
        "settled_on": pd.to_datetime(cf["settlement_date"], format="%d/%m/%Y").dt.tz_localize(IST),
        "utr": cf["utr_no"],
    })
    return pd.concat([rz_out, cf_out], ignore_index=True)


def load_refunds(path):
    df = _read(path)
    df["amount_p"] = rupees_to_paise(df["amount"])
    df["created_at"] = pd.to_datetime(df["created_at"]).dt.tz_convert(IST)
    return df


def load_chargebacks(path):
    df = _read(path)
    df["amount_p"] = rupees_to_paise(df["amount"])
    df["opened_at"] = pd.to_datetime(df["opened_at"]).dt.tz_localize(IST)
    return df


def load_cod(path):
    df = _read(path)
    df["collected_p"] = rupees_to_paise(df["cod_collected"])
    df["remitted_p"] = rupees_to_paise(df["remitted_amount"])
    df["remittance_date"] = pd.to_datetime(df["remittance_date"]).dt.tz_localize(IST)
    return df


def load_bank(path):
    df = _read(path)
    df["credit_p"] = rupees_to_paise(df["credit"].replace("", "0"))
    df["debit_p"] = rupees_to_paise(df["debit"].replace("", "0"))
    df["date"] = pd.to_datetime(df["date"], format="%d-%b-%Y").dt.tz_localize(IST)
    df["utr"] = df["narration"].str.extract(r"NEFT/(UTR\d+)/", expand=False)
    df["remit_ref"] = df["narration"].str.extract(r"IMPS/([A-Za-z0-9-]+)/", expand=False)
    return df