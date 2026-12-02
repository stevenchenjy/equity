"""Build isolated synthetic journals using the unmodified Phase VI recording entry point."""

from pathlib import Path
from experiments.phase_vi.shadow import demo, journal
from experiments.phase_vi.shadow.common import ANCHOR, clock, next_session


def make(home: Path, name, count=None):
    home.mkdir(parents=True, exist_ok=True)
    (home / "run.lock").touch()
    original = name == "original"
    db, _ = journal.start(
        home,
        clock(ANCHOR, 12).isoformat(),
        "synthetic",
        "04d84957" if original else "reporting-fixture",
    )
    try:
        if name == "normal" or original:
            d = ANCHOR
            for i in range(count if count is not None else (25 if original else 24)):
                source = demo.native(d) if i == 1 else None
                if source:
                    journal.take(
                        db,
                        "intraday/" + str(d),
                        demo.make_packet(d, source, "intraday"),
                    )
                packet = demo.make_packet(d, source)
                if i == 2 and not original:
                    packet["optional_quote_errors"] = {
                        "MISSING": "synthetic unavailable mark"
                    }
                journal.take(db, "close/" + str(d), packet)
                d = next_session(d)
        elif name != "empty":
            raise ValueError("unknown fixture")
        journal.head(db, home)
    finally:
        db.close()
