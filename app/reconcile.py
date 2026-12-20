"""Run all rules and write output/exceptions.csv.
Usage:  python -m app.reconcile C:\\dev\\recon-data
"""
import os, sys
from . import rules


def main(data_dir, out_path="output/exceptions.csv"):
    df = rules.run_all(data_dir)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    df.to_csv(out_path, index=False)
    print(df.groupby("type").agg(count=("type", "size"), rupees=("amount_rs", "sum")).round(2))
    print(f"\n{len(df)} exceptions written to {out_path}")


if __name__ == "__main__":
    main(sys.argv[1])
