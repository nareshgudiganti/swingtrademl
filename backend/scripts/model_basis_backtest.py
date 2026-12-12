# ruff: noqa: E501  (long plain-English text)
"""Read-only back-test of the training-basis drift bands on stored feature snapshots (#526 R2, design 5.3).

For one saved model file, slide a window over the stored daily snapshots and print how many inputs the proposed bands
would have flagged in each window. Writes nothing. Pass the database explicitly:

    DATABASE_URL=postgresql+psycopg://... python scripts/model_basis_backtest.py <model.joblib> [window] [step]
"""

from __future__ import annotations

import sys

import joblib

from swing_trade_ml.db.session import session_scope
from swing_trade_ml.services import model_basis_drift as mbd


def main() -> int:
    path = sys.argv[1]
    window = int(sys.argv[2]) if len(sys.argv) > 2 else 20
    step = int(sys.argv[3]) if len(sys.argv) > 3 else 5
    bundle = joblib.load(path)
    with session_scope() as db:
        frame, dates = mbd.recent_frame(db, 10_000)
    if frame.empty:
        print("no stored snapshots")
        return 1
    print(
        f"model {path}: {len(bundle['feature_names'])} inputs; snapshots {dates[0]} to {dates[-1]} ({len(dates)} days)"
    )
    print(f"bands: shift > {mbd._bands()[0]} SD, spread outside [{mbd._bands()[1]}, {mbd._bands()[2]}]")
    for w in mbd.backtest(frame, dates, bundle, window_days=window, step_days=step):
        print(w)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
