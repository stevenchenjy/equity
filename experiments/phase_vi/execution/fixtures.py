"""Deterministic artificial tapes and order examples. No observed fills."""

from .simulator import advance

D0 = "2026-12-01T16:00:00-05:00"
D1 = "2026-12-02T16:00:00-05:00"
D2 = "2026-12-03T16:00:00-05:00"
D3 = "2026-12-04T16:00:00-05:00"
D4 = "2026-12-07T16:00:00-05:00"


def q(at, mark, **kw):
    return dict(
        dict(
            asof=at,
            mark=mark,
            bid=mark,
            ask=mark,
            depth=10000,
            delta=1,
            spot=mark,
            source="simulated_fixture",
        ),
        **kw,
    )


def order(i, legs, created=D0, eligible=D1, expires=None, **kw):
    return dict(
        dict(
            id=i,
            decision_id="decision-" + i,
            opportunity_id="opportunity-" + i,
            created_at=created,
            eligible_at=eligible,
            expires_at=expires or eligible,
            type="market",
            tif="DAY",
            legs=[dict(symbol=s, quantity=n) for s, n in legs],
        ),
        **kw,
    )


def tick(st, at, p, **kw):
    return advance(
        st, at=at, quotes={"EQ": q(at, p, borrow_rate=0.12, borrow_available=500)}, **kw
    )


def spec(strike, kind="call", settlement="physical"):
    return dict(
        kind=kind,
        underlying="EQ",
        multiplier=100,
        strike=strike,
        expiry="2026-12-04",
        step=1,
        settlement=settlement,
        exercise_style="american",
    )


def chain(at, spot=100):
    out = {"EQ": q(at, spot, borrow_rate=0.12, borrow_available=1000)}
    for s, k, side, delta in [
        ("C100", 100, "call", 0.55),
        ("C110", 110, "call", 0.25),
        ("P95", 95, "put", -0.3),
    ]:
        intrinsic = max(0, (spot - k) * (1 if side == "call" else -1))
        px = intrinsic + (0 if at == D3 else (5 if s == "C100" else 2))
        out[s] = q(at, px, spot=spot, delta=delta, gamma=0.01, vega=0.09, theta=-0.01)
    return out
