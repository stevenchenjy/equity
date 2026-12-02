"""Owner terminal viewer; no file or market-data archive output."""

import argparse
from datetime import UTC, datetime

from . import build, persistable, render


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", nargs="+", default=["ETN", "CRM", "QQQ"])
    parser.add_argument(
        "--live",
        action="store_true",
        help="display licensed numerical terms in this owner-controlled terminal",
    )
    parser.add_argument(
        "--portfolio",
        action="store_true",
        help="use the latest available separately clocked private account evidence to check share-lot coverage",
    )
    args = parser.parse_args()
    at = datetime.now(UTC)
    portfolio = {}
    if args.portfolio:
        from ..portfolio import build as household

        portfolio = household(at)
    from ..research.prices import load_public_closes

    portfolio["public_reference_prices"] = load_public_closes(at, args.symbols)
    report = build(at, args.symbols, portfolio)
    print(render(report if args.live else persistable(report)))


if __name__ == "__main__":
    main()
