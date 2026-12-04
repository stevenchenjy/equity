"""Construct a dated broker-independent trailing seed, with complete 21-day calendar checks."""

from concurrent.futures import ThreadPoolExecutor
import gzip, json, subprocess
import requests
import pandas as pd
from common import ARCHIVE, CACHE, EXCHANGES, ordinary, write_json
from prices import bars

DATE = "2026-12-02"


def run():
    names = {}
    for ex in EXCHANGES:
        j = json.loads(
            subprocess.check_output(
                [
                    "git",
                    "--git-dir",
                    str(CACHE / "symbols.git"),
                    "show",
                    ARCHIVE + f":{ex}/{ex}_full_tickers.json",
                ]
            )
        )
        names.update(
            {
                r["symbol"]: (r["name"], r.get("sector") or "Unknown")
                for r in j
                if ordinary(r["symbol"], r["name"])
            }
        )
    dates = bars("AAPL").loc[:DATE].tail(21).index

    def one(s):
        cached = bars(s)
        key = s.replace("/", "-").replace(".", "-")
        if cached.empty:
            path = CACHE / "seed_inputs" / (key + ".gz")
            try:
                if not path.is_file():
                    a, b = [
                        int(pd.Timestamp(d, tz="UTC").timestamp())
                        for d in ["2026-10-15", "2026-12-03"]
                    ]
                    r = requests.get(
                        f"https://query1.finance.yahoo.com/v8/finance/chart/{key}",
                        params=dict(interval="1d", period1=a, period2=b),
                        headers={"User-Agent": "Mozilla/5.0"},
                        timeout=10,
                    )
                    r.raise_for_status()
                    v = r.json()["chart"]["result"][0]
                    if v["meta"]["currency"] != "USD" or v["meta"]["symbol"] != key:
                        return
                    path.parent.mkdir(exist_ok=True, parents=True)
                    path.write_bytes(gzip.compress(r.content, mtime=0))
                j = json.loads(gzip.decompress(path.read_bytes()))["chart"]["result"][0]
                f = pd.DataFrame(
                    j["indicators"]["quote"][0],
                    index=pd.to_datetime(j["timestamp"], unit="s", utc=True)
                    .tz_convert("America/New_York")
                    .tz_localize(None)
                    .normalize(),
                )
                if j.get("events", {}).get("splits"):
                    return
                close = f.close
                vol = f.volume
                change = close.pct_change(fill_method=None)
            except (
                requests.RequestException,
                ValueError,
                IndexError,
                KeyError,
                TypeError,
            ):
                return
        else:
            close = cached.raw_close
            vol = cached.volume / cached.unit
            change = cached.move
        frame = (
            pd.DataFrame(dict(price=close, vol=vol, change=change))
            .reindex(dates)
            .tail(20)
        )
        if (
            len(frame) != 20
            or frame.isna().any().any()
            or min(frame.vol) <= 0
            or min(frame.price) <= 0
        ):
            return
        return s, dict(
            name=names[s][0],
            sector=names[s][1],
            prices=list(frame.price),
            volumes=list(frame.vol),
            returns=list(frame.change),
        )

    with ThreadPoolExecutor(8) as ex:
        result = dict(x for x in ex.map(one, sorted(names)) if x)
    write_json(CACHE / "seed.json", dict(day=DATE, commit=ARCHIVE, symbols=result))
    print("Dated seed", len(result), "of", len(names), flush=True)


if __name__ == "__main__":
    run()
