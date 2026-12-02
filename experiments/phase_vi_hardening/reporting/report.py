"""Read-only as-of reporting for the existing five registered Phase VI shadow portfolios."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.phase_vi.shadow.common import HOME, UTC, stamp
from . import custody
from .evidence import evidence, window, receipt_digest
from .measures import assemble
from .render import aggregate, markdown


def build(
    home,
    frequency,
    as_of,
    period=None,
    session_number=None,
    fixture=False,
    extra_health=None,
):
    as_of = stamp(as_of)
    start, end, limit = window(frequency, period, session_number, as_of)
    ev = evidence(
        home,
        limit,
        session_number=session_number,
        fixture=fixture,
        extra_health=extra_health,
    )
    result = assemble(ev, frequency, start, end, session_number)
    result["requested_as_of"] = as_of.isoformat()
    return result, ev["collector"]["receipt"]


def serialize(r):
    return (
        json.dumps(r, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
        + "\n"
    ).encode()


def save(r, health, out, summary_only):
    out = Path(out).expanduser().absolute()
    if out.resolve().is_relative_to(HOME.resolve()):
        raise ValueError("choose an output directory outside the source ledger home")
    prospective = r["evidence_class"] != "synthetic"
    private = prospective and not summary_only
    if prospective:
        custody.private_directory(custody.PRIVATE)
    if private or out.is_relative_to(custody.PRIVATE):
        custody.private_directory(custody.PRIVATE, out, create=True)
    else:
        if out.is_symlink():
            raise ValueError("refusing symlink report directory")
        out.mkdir(mode=0o700, parents=True, exist_ok=True)
    if summary_only:
        data = aggregate(r)
        body = (
            f"# {r['frequency'].capitalize()} reporting verification\n\n"
            f"Information cutoff {data['effective_cutoff']}. The {data['evidence_class'] or 'pre-registration'} "
            f"prefix contains {data['sealed_events']} sealed event{'s' if data['sealed_events'] != 1 else ''} for {data['registered_books']} registered books. "
            f"The requested window contains {data['sample']['return_intervals']} completed return intervals, "
            f"{data['simulated_fills']} simulated fills and {data['unresolved_fills']} unresolved fill links. "
            f"The latest eligible collector health status was {data['health_status']} at {data['checked_health_at'] or 'an unavailable time'}.\n"
        )
        pairs = {"summary.json": serialize(data), "summary.md": body.encode()}
    else:
        pairs = {"report.json": serialize(r), "report.md": markdown(r).encode()}
        if health is not None:
            pairs["collector-health-receipt.json"] = serialize(health)
    if health and r["evidence_class"] == "prospective":
        archive = custody.private_directory(
            custody.PRIVATE, custody.PRIVATE / "health-receipts", create=True
        )
        witness = archive / (receipt_digest(health) + ".json")
        raw = serialize(health)
        custody.publish(witness, raw, private=True)
    for name, content in pairs.items():
        existing = custody.read(out / name, private=private, missing=True)
        if existing is not None and existing != content:
            raise ValueError(
                "different report already exists; choose a new output directory"
            )
    for name, content in pairs.items():
        custody.publish(out / name, content, private=private)
    return sorted(pairs)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("frequency", choices=["weekly", "monthly", "checkpoint"])
    p.add_argument("--period", help="weekly YYYY-Www or ISO date, monthly YYYY-MM")
    p.add_argument("--session", type=int)
    p.add_argument(
        "--as-of", help="offset-aware ISO timestamp; defaults to this invocation's time"
    )
    p.add_argument("--fixture", choices=["normal", "empty", "original"])
    p.add_argument("--out", type=Path)
    p.add_argument(
        "--aggregate",
        action="store_true",
        help="publish only sample and integrity counts",
    )
    p.add_argument(
        "--health-receipt",
        type=Path,
        help="optional saved operating receipt for a historical cutoff",
    )
    args = p.parse_args()
    asof = stamp(args.as_of) if args.as_of else datetime.now(UTC)
    if not args.fixture and asof > datetime.now(UTC):
        p.error("prospective as-of cutoff is in the future")
    os.umask(0o077)
    if args.fixture:
        from .fixtures import make

        with TemporaryDirectory() as temp:
            home = Path(temp)
            make(home, args.fixture)
            r, h = build(
                home, args.frequency, asof, args.period, args.session, fixture=True
            )
    else:
        r, h = build(
            HOME,
            args.frequency,
            asof,
            args.period,
            args.session,
            extra_health=args.health_receipt,
        )
    stamp_dir = asof.strftime("%Y%m%dT%H%M%S%fZ")
    out = (
        (
            args.out
            or custody.PRIVATE
            / (args.fixture or "prospective")
            / args.frequency
            / (str(args.session or r["start"]))
            / stamp_dir
        )
        .expanduser()
        .absolute()
    )
    names = save(r, h, out, args.aggregate)
    print(
        json.dumps(
            dict(
                directory=str(out),
                files=names,
                sample=r["sample"],
                unresolved_fills=r["unresolved_fills"],
            ),
            sort_keys=True,
        )
    )
    return 1 if r["unresolved_fills"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
