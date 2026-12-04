"""Seal one post-close research observation. Reuses the installed read-only broker transport."""

import argparse
import json
import os
import sys
from tempfile import NamedTemporaryFile
import pandas as pd
from market import CACHE, EX, THEMES
from scan import scan

sys.path.insert(0, str(EX.parent))
from experiments.phase_vi.execution.calendar_clock import (
    session,
    latest_completed,
    EARLY,
)
from experiments.operational_integration.broker.transport import CodexMCP
from experiments.operational_integration.broker.adapter import Reader, rows


def observe():
    now = pd.Timestamp.now(tz="UTC")
    day = latest_completed(now.to_pydatetime())
    if day != now.tz_convert("America/New_York").date():
        raise ValueError(
            "A completed regular session on this exchange date is required"
        )
    root = CACHE / "observations"
    root.mkdir(exist_ok=True)
    path = root / (str(day) + ".json")
    if path.exists():
        return json.loads(path.read_text())
    dates = [
        str(d.date())
        for d in pd.date_range(pd.Timestamp(day) - pd.Timedelta(days=45), day)
        if session(d.date())
    ][-21:]
    end = pd.Timestamp(
        str(day) + (" 13:00" if str(day) in EARLY else " 16:00"), tz="America/New_York"
    )
    if now < end + pd.Timedelta(minutes=20):
        raise ValueError("Await publication of the session close")
    frames = []
    evidence = []
    with CodexMCP() as broker:
        reader = Reader(broker, provenance="authenticated_mcp")
        for s in THEMES:
            response = reader.read(
                "quote_history_kline",
                dict(
                    symbol="US." + s,
                    start=dates[0],
                    end=str(day),
                    ktype=2,
                    autype=1,
                    num=30,
                    extended_time=0,
                ),
            )
            f = pd.DataFrame(rows(response["data"], "quote_history_kline")).sort_values(
                "date"
            )
            frame = pd.DataFrame(
                dict(
                    date=pd.to_datetime(f.date.astype(str), format="%Y%m%d"),
                    symbol=s,
                    raw_close=f.close,
                    adjusted_open=f.open,
                    adjusted_close=f.close,
                    dollar_volume=f.turnover,
                    volume=f.volume,
                )
            )
            if list(frame.date.dt.strftime("%Y-%m-%d")) != dates:
                raise ValueError("Incomplete regular-session series")
            frames.append(frame)
            evidence.append(
                dict(
                    symbol=s,
                    payload_sha256=response["payload_sha256"],
                    received_at=response["received_at"],
                    volume_multiple=round(
                        float(f.volume.iloc[-1] / f.volume.iloc[:-1].median()), 4
                    ),
                    positive_day=bool(f.close.iloc[-1] > f.close.iloc[-2]),
                )
            )
    observed = pd.Timestamp.now(tz="UTC").isoformat()
    roster = dict(
        as_of=str(day),
        members=THEMES,
        sessions=dates,
        source="Locked four-company research roster",
        session_close=end.isoformat(),
        observed_at=observed,
    )
    watch = scan(pd.concat(frames), roster, str(day), "relative_volume")
    receipt = dict(
        session=str(day),
        observed_at=observed,
        decision=watch,
        source="authenticated Moomoo regular-session bars",
        inputs=evidence,
        simulated_fills=0,
        live_orders=0,
    )
    # A successful first writer owns this session's immutable receipt.
    with NamedTemporaryFile(mode="w", dir=root) as tmp:
        json.dump(receipt, tmp, indent=2)
        tmp.write("\n")
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            pass
    return json.loads(path.read_text())


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--broker-read", required=True, action="store_true")
    if p.parse_args().broker_read:
        print(json.dumps(observe(), indent=2))
