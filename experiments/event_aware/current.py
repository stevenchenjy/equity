"""Create the case-by-case research economics from retained broker receipts."""

import json
from .runtime import rank, merge_depth, historical_features
from .classifier import HERE, classify, moment
from .instruments import routes
from experiments.market_wide.common import OUT, CACHE


def run(out):
    def load(name):
        return json.loads((OUT / (name + ".json")).read_text())

    base = load("current_screen")
    qmap = {q["symbol"]: q for q in base["stage_two"]}
    deep = dict(
        instruments=load("current_instruments"),
        listed_stock_products=load("current_listed_products"),
    )
    if (out / "additional_instruments.json").exists():
        deep = merge_depth(
            deep, json.loads((out / "additional_instruments.json").read_text())
        )
    capacities = load("instrument_limits")
    more = out / "additional_capacity.json"
    if more.exists():
        capacities.update(json.loads(more.read_text()).get("limits", {}))
    facts = json.loads((HERE / "evidence.json").read_text())
    at = moment(base["received"])
    baseline = json.loads((CACHE / "seed.json").read_text())
    if baseline["day"] == "2026-12-02":
        historical_features(qmap.values(), baseline)
    events = {s: classify(q, facts.get(s, []), at) for s, q in qmap.items()}
    candidates, selected = rank(
        list(qmap.values()), events, json.loads((HERE / "model.json").read_text())
    )
    output = {}
    for c in candidates:
        s = c["symbol"]
        q = dict(qmap[s])
        asset = deep["instruments"]["assets"].get(s, {})
        if asset.get("book", {}).get("ask"):
            b = asset["book"]
            q.update(
                ask=b["ask"],
                bid=b["bid"],
                asof=b["asof"],
                received_at=b["available_at"],
                venue=b["venue"],
                bid_size=b["bid_size"],
                ask_size=b["ask_size"],
            )
        output[s + "/" + c["rule"] + "/" + str(c["hold"])] = dict(
            **c,
            event=events[s],
            source_quote=q,
            scenarios=routes(
                q,
                events[s],
                c["forecast"],
                c["hold"],
                deep,
                capacities.get(s, {}),
                instrument_caps=capacities,
            ),
            regular_execution=False,
        )
    (out / "opportunity_routes.json").write_text(
        json.dumps(output, indent=2, sort_keys=True, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    run(OUT.parents[1] / "event-aware-20261203/results")
