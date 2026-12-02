"""Physical directories for private report evidence and no-follow access to output files."""

import errno
import os
from pathlib import Path
import stat

from experiments.phase_vi.shadow.market import atomic

PRIVATE = Path.home() / "Library/Application Support/EquityPhaseVIReports"


def private_directory(root, target=None, *, create=False):
    root = Path(root).expanduser().absolute()
    target = Path(target).expanduser().absolute() if target is not None else root
    if (
        root.resolve() != root
        or ".." in target.parts
        or not target.is_relative_to(root)
    ):
        raise ValueError(
            "private report directory must be inside its physical owner-only root"
        )
    branch = root
    for name in ("", *target.relative_to(root).parts):
        branch = branch / name
        try:
            st = branch.lstat()
        except FileNotFoundError:
            if not create:
                return None
            try:
                branch.mkdir(mode=0o700)
            except FileExistsError:
                pass
            st = branch.lstat()
        if (
            not stat.S_ISDIR(st.st_mode)
            or st.st_uid != os.getuid()
            or st.st_mode & 0o077
        ):
            raise ValueError(
                "private directory requires physical owner-only directories"
            )
    return target


def regular(path, *, private=False, missing=False):
    try:
        st = path.lstat()
    except FileNotFoundError:
        if missing:
            return False
        raise
    if not stat.S_ISREG(st.st_mode):
        raise ValueError("expected a regular nonsymlink file: " + path.name)
    if private and (st.st_uid != os.getuid() or st.st_mode & 0o077):
        raise ValueError("private file requires owner-only permissions: " + path.name)
    return True


def read(path, *, private=False, missing=False):
    if not regular(path, private=private, missing=missing):
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ValueError("refusing to follow a file symlink: " + path.name) from exc
        raise
    with os.fdopen(fd, "rb") as handle:
        st = os.fstat(handle.fileno())
        if not stat.S_ISREG(st.st_mode) or (
            private and (st.st_uid != os.getuid() or st.st_mode & 0o077)
        ):
            raise ValueError("unsafe file descriptor for " + path.name)
        return handle.read()


def publish(path, content, *, private=False):
    existing = read(path, private=private, missing=True)
    if existing is not None and existing != content:
        raise ValueError(
            "different evidence already exists; choose a new output directory"
        )
    atomic(path, content)
    if read(path, private=private) != content:
        raise ValueError("report output conflicts with its sealed bytes")
