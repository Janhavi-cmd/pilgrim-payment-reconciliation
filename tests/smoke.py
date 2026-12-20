import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import normalize as n

d = sys.argv[1]
p = lambda f: os.path.join(d, f)
orders = n.load_orders(p("store_orders.csv"))
pay = n.load_payments(p("razorpay_payments.csv"), p("cashfree_payments.csv"))
st = n.load_settlements(p("razorpay_settlements.csv"), p("cashfree_settlements.csv"))
bank = n.load_bank(p("bank_statement.csv"))
print("orders", len(orders), "| payments", len(pay), "| settlement rows", len(st), "| bank rows", len(bank))
print(pay.groupby("gateway").amount_p.sum() / 100)
batch = st.groupby("utr").net_p.sum()
b = bank.dropna(subset=["utr"]).set_index("utr").credit_p
cmp = (batch.reindex(b.index) - b)
print("UTR batches matched to bank:", len(b), "| amount differences:", int((cmp != 0).sum()))
print(cmp[cmp != 0].head(10) / 100)