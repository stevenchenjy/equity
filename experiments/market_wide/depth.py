"""Select bounded deeper observations from the preceding screen. No model invocation."""

from datetime import datetime, timedelta
from experiments.operational_integration.broker.adapter import rows
from experiments.investment_intelligence.instruments.market import collect
from experiments.market_wide.catalysts import recent


def read_bars(reader, names, day):
    output = {}
    for s in names:
        try:
            rec = reader.read(
                "quote_history_kline",
                dict(
                    symbol="US." + s,
                    start=str(day),
                    end=str(day + timedelta(days=1)),
                    ktype=6,
                    autype=0,
                    num=80,
                    extended_time=0,
                ),
            )
            bars = rows(rec["data"], "quote_history_kline")
            output[s] = dict(
                received=rec["received_at"],
                hash=rec["payload_sha256"],
                bars=[
                    {
                        k: r.get(k)
                        for k in (
                            "date",
                            "time_key",
                            "open",
                            "high",
                            "low",
                            "close",
                            "volume",
                        )
                    }
                    for r in bars
                    if str(r.get("date")) == str(day).replace("-", "")
                    and 0
                    < (r.get("time_key") or 0)
                    <= datetime.fromisoformat(rec["received_at"]).timestamp() * 1000
                ],
            )
            if not output[s]["bars"]:
                output[s]["error"] = "no_completed_five_minute_bars"
        except Exception as exc:
            output[s] = dict(error=getattr(exc, "code", type(exc).__name__))
    return output


def review(conn, syms, at):
    if not syms:
        return {}
    output = {}
    try:
        data = collect(conn, syms)
        output["instruments"] = {
            k: data[k]
            for k in (
                "assets",
                "options",
                "margins",
                "issues",
                "completed_at",
                "session",
                "request_telemetry",
            )
        }
    except Exception as exc:
        output["instrument_error"] = getattr(exc, "code", type(exc).__name__)
    try:
        output["filings"] = recent(syms, at)
    except (OSError, ValueError, KeyError) as exc:
        output["filing_error"] = type(exc).__name__
    return output
