import pandas as pd
from . import normalize as n

# These four are NOT hard-coded: run_all() works them out from the files it is given,
# so a different month's data (as in the interview) is handled without code changes.
AS_OF = MONTH_START = MONTH_END = RZ_EXPORT_START = None
COD_DEADLINE_DAYS = 10


def exc(kind, amount_p, evidence, order_id="", payment_id="", gateway=""):
    return {"type": kind, "order_id": order_id, "payment_id": payment_id,
            "gateway": gateway, "amount_rs": amount_p / 100, "evidence": evidence}


def load_all(d):
    import os
    p = lambda f: os.path.join(d, f)
    return dict(
        orders=n.load_orders(p("store_orders.csv")),
        pay=n.load_payments(p("razorpay_payments.csv"), p("cashfree_payments.csv")),
        st=n.load_settlements(p("razorpay_settlements.csv"), p("cashfree_settlements.csv")),
        refunds=n.load_refunds(p("refunds.csv")),
        cb=n.load_chargebacks(p("chargebacks.csv")),
        cod=n.load_cod(p("cod_remittances.csv")),
        bank=n.load_bank(p("bank_statement.csv")),
    )


def payment_rules(orders, pay):
    out = []
    cap = pay[pay.captured]
    ordmap = orders.set_index("order_id")

    # 1. same order charged more than once
    for oid, g in cap.groupby("order_id"):
        if len(g) > 1 and oid in ordmap.index:
            total = ordmap.at[oid, "total_p"]
            extra = g.amount_p.sum() - total
            ids = ", ".join(f"{r.gateway}:{r.payment_id}" for r in g.itertuples())
            out.append(exc("DUPLICATE_CAPTURE", extra,
                           f"{len(g)} successful payments ({ids}) for one order of Rs {total/100:.2f}; refund the extra",
                           oid, g.payment_id.iloc[-1], "+".join(sorted(set(g.gateway)))))

    # 2. money taken for an order the store has never heard of
    for r in cap[~cap.order_id.isin(ordmap.index)].itertuples():
        out.append(exc("UNKNOWN_ORDER", r.amount_p,
                       f"{r.gateway} captured Rs {r.amount_p/100:.2f} for order {r.order_id}, which is not in the store",
                       r.order_id, r.payment_id, r.gateway))

    # 3. captured amount differs from order total
    first = cap.drop_duplicates("order_id")
    m = first.merge(orders[["order_id", "total_p"]], on="order_id")
    for r in m[m.amount_p != m.total_p].itertuples():
        out.append(exc("AMOUNT_MISMATCH", r.amount_p - r.total_p,
                       f"{r.gateway} captured Rs {r.amount_p/100:.2f} but order total is Rs {r.total_p/100:.2f}",
                       r.order_id, r.payment_id, r.gateway))

    # 4. store says paid, gateway has no successful payment
    paid = orders[(orders.payment_method == "prepaid") & (orders.financial_status.isin(["paid", "partially_refunded", "refunded"]))]
    for r in paid[~paid.order_id.isin(cap.order_id)].itertuples():
        if r.gateway == "razorpay" and r.created_at < RZ_EXPORT_START:
            out.append(exc("OUTSIDE_EXPORT_WINDOW", r.total_p,
                           "Razorpay export covers November in UTC, so payments in the first 5.5 hours of 1 Nov IST are in the October file; check there",
                           r.order_id, "", r.gateway))
        else:
            out.append(exc("PAID_NO_PAYMENT", r.total_p,
                           f"Store marks order '{r.financial_status}' via {r.gateway or 'unknown gateway'} but no successful payment exists",
                           r.order_id, "", r.gateway))
    return out


def settlement_rules(pay, st):
    out = []
    cap = pay[pay.captured]
    in_month = cap[(cap.ts >= MONTH_START) & (cap.ts < MONTH_END)]
    settled = set(st[st.type == "payment"].entity_id)
    for r in in_month[~in_month.payment_id.isin(settled)].itertuples():
        out.append(exc("NOT_SETTLED", r.amount_p,
                       f"Captured on {r.ts:%d %b} but not in any {r.gateway} settlement up to {AS_OF:%d %b}",
                       r.order_id, r.payment_id, r.gateway))
    # settlement lines for payments we never saw
    known = set(pay.payment_id)
    for r in st[(st.type == "payment") & ~st.entity_id.isin(known)].itertuples():
        out.append(exc("SETTLEMENT_NO_PAYMENT", r.amount_p, f"Settlement {r.settlement_id} pays out {r.entity_id}, which is not in the payment export",
                       "", r.entity_id, r.gateway))
    return out


def bank_rules(st, bank):
    out = []
    batch = st.groupby("utr").agg(net=("net_p", "sum"), gateway=("gateway", "first"))
    credits = bank.dropna(subset=["utr"]).groupby("utr").credit_p.sum()
    for utr, r in batch.iterrows():
        if utr not in credits.index:
            out.append(exc("BATCH_NOT_IN_BANK", r.net, f"{r.gateway} settlement {utr} has no matching bank credit", gateway=r.gateway))
        elif credits[utr] != r.net:
            out.append(exc("BANK_AMOUNT_DIFF", credits[utr] - r.net,
                           f"{r.gateway} batch {utr} should pay Rs {r.net/100:.2f} but bank received Rs {credits[utr]/100:.2f}", gateway=r.gateway))
    for utr in credits.index.difference(batch.index):
        out.append(exc("BANK_CREDIT_UNKNOWN", credits[utr], f"Bank credit via {utr} matches no gateway settlement"))
    return out


def cod_rules(orders, cod, bank):
    out = []
    for r in cod[cod.remitted_p < cod.collected_p].itertuples():
        out.append(exc("COD_SHORT_REMITTED", r.remitted_p - r.collected_p,
                       f"{r.courier} collected Rs {r.collected_p/100:.2f} but remitted Rs {r.remitted_p/100:.2f} (ref {r.remittance_ref})", r.order_id))
    delivered = orders[(orders.payment_method == "cod") & (orders.delivery_status == "delivered")]
    remitted = set(cod.order_id)
    for r in delivered[~delivered.order_id.isin(remitted)].itertuples():
        due = r.delivered_at + pd.Timedelta(days=COD_DEADLINE_DAYS)
        if due < AS_OF:
            out.append(exc("COD_NOT_REMITTED", r.total_p,
                           f"Delivered {r.delivered_at:%d %b}, remittance was due by {due:%d %b} and none received", r.order_id))
    m = cod.merge(delivered[["order_id", "delivered_at", "total_p"]], on="order_id", how="left")
    for r in m.itertuples():
        if pd.notna(r.delivered_at) and r.remittance_date > r.delivered_at.normalize() + pd.Timedelta(days=COD_DEADLINE_DAYS):
            out.append(exc("COD_LATE", 0, f"Remitted {r.remittance_date:%d %b}, more than {COD_DEADLINE_DAYS} days after delivery on {r.delivered_at:%d %b}", r.order_id))
    # remittance batches vs bank IMPS credits
    bank_imps = bank.dropna(subset=["remit_ref"]).groupby("remit_ref").credit_p.sum()
    batches = cod.groupby("remittance_ref").remitted_p.sum()
    for ref, amt in batches.items():
        if ref not in bank_imps.index:
            out.append(exc("COD_BATCH_NOT_IN_BANK", amt, f"COD batch {ref} (Rs {amt/100:.2f}) not found on bank statement"))
        elif bank_imps[ref] != amt:
            out.append(exc("COD_BANK_DIFF", bank_imps[ref] - amt, f"COD batch {ref}: remittance file says Rs {amt/100:.2f}, bank got Rs {bank_imps[ref]/100:.2f}"))
    return out


def refund_rules(orders, refunds, st):
    out = []
    ordmap = orders.set_index("order_id")
    for r in refunds[refunds.status == "failed"].itertuples():
        status = ordmap.financial_status.get(r.order_id, "?")
        note = "store still shows it as refunded" if status in ("refunded", "partially_refunded") else f"store status is '{status}'"
        out.append(exc("REFUND_FAILED", r.amount_p, f"Refund {r.refund_id} failed at {r.gateway}; {note}", r.order_id, r.payment_id, r.gateway))
    done = set(st[st.type == "refund"].entity_id)
    for r in refunds[(refunds.status == "processed") & ~refunds.refund_id.isin(done)].itertuples():
        out.append(exc("REFUND_NOT_DEDUCTED", r.amount_p, f"Refund {r.refund_id} processed but never deducted in a {r.gateway} settlement", r.order_id, r.payment_id, r.gateway))
    return out


def chargeback_rules(cb, st):
    out = []
    adj = set(st[st.type == "adjustment"].entity_id)
    for r in cb.itertuples():
        if r.opened_at > AS_OF:
            out.append(exc("DISPUTE_DATE_AFTER_DATA", r.amount_p, f"Dispute {r.dispute_id} dated {r.opened_at:%d %b}, after the data cut-off; verify", payment_id=r.payment_id, gateway=r.gateway))
        elif r.status in ("open", "lost") and r.dispute_id not in adj:
            out.append(exc("DISPUTE_NOT_DEDUCTED", r.amount_p, f"Dispute {r.dispute_id} is {r.status} but no settlement deduction found", payment_id=r.payment_id, gateway=r.gateway))
        elif r.status == "won" and r.dispute_id in adj:
            out.append(exc("WON_DISPUTE_DEDUCTED", r.amount_p, f"Dispute {r.dispute_id} was won but was still deducted", payment_id=r.payment_id, gateway=r.gateway))
    return out


def set_period(t):
    """AS_OF = last date seen in settlements/bank. Month = the month most orders were created in.
    Razorpay's export is cut at UTC month boundaries, i.e. 5h30m after midnight IST."""
    global AS_OF, MONTH_START, MONTH_END, RZ_EXPORT_START
    AS_OF = max(t["st"].settled_on.max(), t["bank"].date.max()).normalize()
    mid = t["orders"].created_at.median()
    MONTH_START = pd.Timestamp(year=mid.year, month=mid.month, day=1, tz=n.IST)
    MONTH_END = MONTH_START + pd.offsets.MonthBegin(1)
    RZ_EXPORT_START = MONTH_START + pd.Timedelta(hours=5, minutes=30)


def run_all(d):
    t = load_all(d)
    set_period(t)
    out = (payment_rules(t["orders"], t["pay"]) + settlement_rules(t["pay"], t["st"]) + bank_rules(t["st"], t["bank"])
           + cod_rules(t["orders"], t["cod"], t["bank"]) + refund_rules(t["orders"], t["refunds"], t["st"]) + chargeback_rules(t["cb"], t["st"]))
    return pd.DataFrame(out)