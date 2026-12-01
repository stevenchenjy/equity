"""Commit the decision, report, rendered briefs and continuity state as one generation."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import uuid
from pathlib import Path

from daily_common import (ROOT, DAILY_DECISION_JSON_PATH, DAILY_DECISION_REPORT_PATH,
                          DAILY_BRIEF_TEXT_PATH, DAILY_BRIEF_HTML_PATH, DAILY_DECISION_STATE_PATH,
                          ExclusiveFileLock, canonical_sha256, sha256_file)

DECISION, REPORT, TEXT, HTML, STATE = tuple(str(path.relative_to(ROOT)) for path in (
    DAILY_DECISION_JSON_PATH, DAILY_DECISION_REPORT_PATH, DAILY_BRIEF_TEXT_PATH,
    DAILY_BRIEF_HTML_PATH, DAILY_DECISION_STATE_PATH))
CAPITAL = "08_reviews/current/capital_decision.local.json"
RISK = "04_research/company_research/held_position_risk.local.json"
QUEUE = "08_reviews/decision_resolution.local/queue.json"
MEMBERS = (DECISION, REPORT, TEXT, HTML, STATE, CAPITAL, RISK, QUEUE)
STORE = Path("08_reviews/decision_publications.local")
MANIFEST = "manifest.json"


def encode(payload) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def _fsync_directory(directory: Path) -> None:
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _regular_location(root: Path, path: Path) -> None:
    # Use resolved checkout root (on macOS /tmp itself is a symlink).
    if not path.is_relative_to(root) or path.resolve() != path:
        raise ValueError("decision_publication_unsafe_path")


def _alias(root: Path, member: str) -> str:
    return os.path.relpath(root / STORE / "current" / Path(member).name, (root / member).parent)


def _current(root: Path):
    store = root / STORE
    _regular_location(root, store)
    pointer = store / "current"
    if not pointer.is_symlink():
        if pointer.exists():
            raise ValueError("decision_publication_pointer_invalid")
        return None
    target = os.readlink(pointer)
    if not re.fullmatch(r"generations/[0-9a-f]{64}", target):
        raise ValueError("decision_publication_pointer_invalid")
    directory = store / target
    _regular_location(root, directory / MANIFEST)
    manifest = json.loads((directory / MANIFEST).read_bytes())
    if (canonical_sha256(manifest) != directory.name or manifest.get("schema") != "equity_decision_publication_v1"
            or not set(manifest["members"]).issubset(MEMBERS)):
        raise ValueError("decision_publication_manifest_invalid")
    return directory, manifest


def snapshot_paths(root: Path, members) -> dict[str, Path]:
    """Pin one pointer read. Each path returned belongs to the same immutable manifest."""
    root = root.resolve()
    current = _current(root)
    paths = {}
    for name in members:
        member = str(name)
        if member not in MEMBERS:
            raise ValueError("decision_publication_unknown_member")
        path = root / member
        _regular_location(root, path.parent)
        if path.is_symlink() and os.readlink(path) != _alias(root, member):
            raise ValueError("decision_publication_alias_invalid")
        if current:
            directory, manifest = current
            if not path.is_symlink():
                # Legacy adoption first snapshots the files, then links them
                # one by one without changing their contents.
                if manifest["kind"] != "legacy" or (path.exists()
                        and sha256_file(path) != manifest["members"].get(member)):
                    raise ValueError("decision_publication_alias_missing_or_changed")
            path = directory / Path(member).name
            _regular_location(root, path)
            expected = manifest["members"].get(member)
            if expected is not None and (not path.is_file() or sha256_file(path) != expected):
                raise ValueError("decision_publication_member_changed")
            if expected is None and path.exists():
                raise ValueError("decision_publication_unregistered_member")
        elif path.is_symlink():
            # During first installation all aliases are installed before the pointer.
            # A legitimate dangling alias still represents an unavailable publication.
            if path.exists():
                raise ValueError("decision_publication_pointer_missing")
        paths[member] = path
    return paths


def _write_file(path: Path, data: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(data)
        os.fchmod(stream.fileno(), 0o400)
        stream.flush()
        os.fsync(stream.fileno())


def _stage(store: Path, content: dict[str, bytes], kind: str) -> Path:
    generations = store / "generations"
    _regular_location(store, generations)
    generations.mkdir(mode=0o700, exist_ok=True)
    manifest = {"schema": "equity_decision_publication_v1", "kind": kind,
                "members": {key: hashlib.sha256(raw).hexdigest() for key, raw in content.items()}}
    final = generations / canonical_sha256(manifest)
    _regular_location(store, final)
    if final.exists():
        for filename, raw in [(MANIFEST, encode(manifest)), *((Path(key).name, raw) for key, raw in content.items())]:
            _regular_location(final, final / filename)
            if (final / filename).read_bytes() != raw:
                raise ValueError("decision_publication_generation_conflict")
        return final
    with tempfile.TemporaryDirectory(prefix=".stage-", dir=generations) as stage:
        directory = Path(stage)
        for name, raw in content.items():
            _write_file(directory / Path(name).name, raw)
        _write_file(directory / MANIFEST, encode(manifest))
        _fsync_directory(directory)
        directory.rename(final)
        _fsync_directory(generations)
    return final


def _replace_link(path: Path, target: str) -> None:
    temporary = path.with_name("." + path.name + "." + uuid.uuid4().hex)
    temporary.symlink_to(target)
    try:
        os.replace(temporary, path)
        _fsync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def publish(root: Path, content: dict[str, bytes], *, kind: str) -> str:
    """Stage durable bytes, install fixed compatibility aliases, then switch once."""
    if set(content) != set(MEMBERS):
        raise ValueError("decision_publication_incomplete")
    root = root.resolve()
    store = root / STORE
    _regular_location(root, store)
    store.mkdir(mode=0o700, parents=True, exist_ok=True)
    with ExclusiveFileLock(store / "publish.lock", wait_timeout_seconds=15):
        current = _current(root)
        # Preserve legacy bytes before installing the first alias. Retrying midway
        # through migration sees the same old content at every public name.
        if current is None:
            legacy = {}
            for member in MEMBERS:
                path = root / member
                _regular_location(root, path.parent)
                if path.is_symlink():
                    if os.readlink(path) != _alias(root, member) or path.exists():
                        raise ValueError("decision_publication_alias_invalid")
                elif path.exists():
                    legacy[member] = path.read_bytes()
            if legacy:
                prior = _stage(store, legacy, "legacy")
                _replace_link(store / "current", str(prior.relative_to(store)))
                current = _current(root)

        generation = _stage(store, content, kind)
        for member in MEMBERS:
            path = root / member
            _regular_location(root, path.parent)
            path.parent.mkdir(parents=True, exist_ok=True)
            target = _alias(root, member)
            if path.is_symlink():
                if os.readlink(path) != target:
                    raise ValueError("decision_publication_alias_invalid")
                continue
            if path.exists() and (not current or sha256_file(path) != current[1]["members"].get(member)):
                raise ValueError("decision_publication_legacy_member_changed")
            _replace_link(path, target)
        _replace_link(store / "current", str(generation.relative_to(store)))
    return generation.name


def publish_account_update(root: Path, plain: bytes, html: bytes) -> str:
    """Preserve the account writer's immediate no-send invalidation, including retries."""
    state_path = snapshot_paths(root, [STATE])[STATE]
    continuity = json.loads(state_path.read_bytes()) if state_path.is_file() else {}
    pending = {"schema_version": "equity_account_update_pending_v1", "decision_code": "account_update_pending",
               "publication_status": "awaiting_recomposition", "automatic_action_allowed": False,
               "send_recommended": False, "human_review_required": False,
               "brief_text_sha256": hashlib.sha256(plain).hexdigest(),
               "brief_html_sha256": hashlib.sha256(html).hexdigest()}
    # The prior analytical continuity counters survive a pending account notice.
    state = {**continuity, "publication_status": pending["publication_status"]}
    return publish(root, {DECISION: encode(pending), REPORT: plain, TEXT: plain,
                          HTML: html, STATE: encode(state), CAPITAL: encode(pending),
                          RISK: encode(pending), QUEUE: encode(pending)}, kind="account_update_pending")


def publish_projection(root: Path, member: str, value: dict) -> None:
    """Independent writers cannot replace a single member of a committed publication."""
    from daily_common import atomic_write_json
    root = root.resolve()
    store = root / STORE
    _regular_location(root, store)
    store.mkdir(parents=True, exist_ok=True, mode=0o700)
    with ExclusiveFileLock(store / "publish.lock", wait_timeout_seconds=15):
        if _current(root) is None:
            atomic_write_json(root / member, value)
        elif snapshot_paths(root, [member])[member].read_bytes() != encode(value):
            raise ValueError("decision_publication_complete_recomposition_required")


def verify(root: Path) -> dict:
    root = root.resolve()
    current = _current(root)
    if current is None:
        raise ValueError("decision_publication_missing")
    directory, manifest = current
    if set(manifest["members"]) != set(MEMBERS) or manifest["kind"] not in ("decision", "account_update_pending"):
        raise ValueError("decision_publication_incomplete")
    paths = snapshot_paths(root, MEMBERS)
    if not all(path.parent == directory for path in paths.values()):
        raise ValueError("decision_publication_changed_during_verification")
    return {"generation": directory.name, "kind": manifest["kind"], "members": manifest["members"]}


def materialize_for_rollback(root: Path, expected: str) -> None:
    """Restore regular files for a pre-generation release without discarding history."""
    from account_access import account_lock
    root = root.resolve()
    store = root / STORE
    with (ExclusiveFileLock(root.parent / ".locks/equity-research-runtime.lock"),
          ExclusiveFileLock(root / "00_project_control/run_logs/daily_pipeline.lock"),
          account_lock(root), ExclusiveFileLock(store / "publish.lock")):
        current = _current(root)
        if current is None or current[0].name != expected or set(current[1]["members"]) != set(MEMBERS):
            raise ValueError("decision_publication_rollback_identity_mismatch")
        directory, manifest = current
        pending = {}
        for member, digest in manifest["members"].items():
            target = root / member
            _regular_location(root, target.parent)
            retained = directory / Path(member).name
            _regular_location(root, retained)
            if sha256_file(retained) != digest:
                raise ValueError("decision_publication_member_changed")
            if target.is_symlink():
                if os.readlink(target) != _alias(root, member):
                    raise ValueError("decision_publication_alias_invalid")
                pending[target] = retained
            elif not target.is_file() or sha256_file(target) != digest:
                raise ValueError("decision_publication_legacy_member_changed")
        for target, retained in pending.items():
            temporary = target.with_name("." + target.name + "." + uuid.uuid4().hex)
            try:
                _write_file(temporary, retained.read_bytes())
                temporary.chmod(0o600)
                os.replace(temporary, target)
                _fsync_directory(target.parent)
            finally:
                temporary.unlink(missing_ok=True)
        (store / "current").unlink()
        _fsync_directory(store)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--materialize-for-rollback", metavar="EXPECTED_GENERATION",
                        help="prepare the visible files for a pre-generation release under the runtime locks")
    args = parser.parse_args()
    if args.materialize_for_rollback:
        materialize_for_rollback(args.root, args.materialize_for_rollback)
        print("Restored regular files for " + args.materialize_for_rollback)
    else:
        print(json.dumps(verify(args.root), sort_keys=True))
