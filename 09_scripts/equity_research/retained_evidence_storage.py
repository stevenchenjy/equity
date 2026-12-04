"""Atomically retain exact objective-evidence views, with verified APFS compression."""

import ctypes
import hashlib
import logging
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

_RETAINED_VIEWS = Path("04_research/company_research/objective_evidence.local/view_history")
_HISTORY_COMPRESSION_MIN_BYTES = 1024 * 1024
_HISTORY_STORAGE_WARNED: set[str] = set()


def _history_storage_fallback(reason: str) -> bool:
    """One content-free warning per reason/process, only for eligible work."""
    if reason not in _HISTORY_STORAGE_WARNED:
        _HISTORY_STORAGE_WARNED.add(reason)
        logging.getLogger(__name__).warning(
            "retained_history_storage_fallback reason=%s; ordinary valid bytes preserved", reason
        )
    return False


def _history_native_metadata(path: Path) -> tuple[dict[str, str], bytes]:
    """Fingerprint ordinary xattrs/ACLs without emitting their private values."""
    library = ctypes.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)
    library.listxattr.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int]
    library.listxattr.restype = ctypes.c_ssize_t
    library.getxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
    library.getxattr.restype = ctypes.c_ssize_t
    encoded = os.fsencode(path)
    def checked(value):
        if value < 0:
            number = ctypes.get_errno()
            raise OSError(number, os.strerror(number))
        return value
    length = checked(library.listxattr(encoded, None, 0, 0))
    names = ctypes.create_string_buffer(length)
    if length:
        checked(library.listxattr(encoded, names, length, 0))
    attributes = {}
    for name in names.raw.split(b'\0'):
        if not name:
            continue
        size = checked(library.getxattr(encoded, name, None, 0, 0, 0))
        value = ctypes.create_string_buffer(size)
        if size:
            checked(library.getxattr(encoded, name, value, size, 0, 0))
        attributes[os.fsdecode(name)] = hashlib.sha256(value.raw).hexdigest()
    process = subprocess.Popen(['/bin/ls', '-lde', str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        output, error = process.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, process.args, stderr=error)
    # The first line names the file; subsequent lines are its ACL entries.
    return attributes, b'\n'.join(output.splitlines()[1:])


def _history_native_metadata_matches(before, after, *, compressed: bool) -> bool:
    before_attrs, before_acl = before
    after_attrs, after_acl = after
    extra = set(after_attrs) - set(before_attrs)
    allowed = {'com.apple.decmpfs', 'com.apple.ResourceFork'} if compressed else set()
    return (before_acl == after_acl and extra <= allowed
            and all(after_attrs.get(name) == digest for name, digest in before_attrs.items()))


def _retained_history_path(path: Path, *, root: Path) -> bool:
    """Recognize only the established private history namespaces, never inputs."""
    path = Path(os.path.abspath(path))
    root = Path(os.path.abspath(root))
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return False
    # A caller's root may use the normal /var -> /private/var alias. Refuse
    # symlinks below that root while accepting its resolved filesystem identity.
    expected_parent = root.resolve().joinpath(*parts[:-1])
    if path.suffix != ".json" or path.parent.resolve() != expected_parent:
        return False
    return parts[:-1] == _RETAINED_VIEWS.parts


def _stream_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def compress_retained_history_temp(path: Path, temporary: Path, *,
                                   root: Path) -> bool:
    """Best-effort APFS compression of unpublished bytes; readers keep plain JSON.

    The ordinary synced temporary remains intact unless a smaller native copy
    passes byte and metadata checks. Unsupported platforms, tool failures and
    declined compression retain the normal valid write. No old history is read,
    removed or rewritten here.
    """
    if sys.platform != "darwin" or not _retained_history_path(path, root=root):
        return False
    original = temporary.lstat()
    if (not stat.S_ISREG(original.st_mode) or original.st_nlink != 1
            or original.st_size < _HISTORY_COMPRESSION_MIN_BYTES
            or getattr(original, "st_flags", 0) & ~getattr(stat, "UF_TRACKED", 0x40)
            or original.st_uid != os.getuid()):
        return False
    directory = None
    try:
        directory = Path(tempfile.mkdtemp(prefix=".history-compression-", dir=temporary.parent))
        candidate = directory / "payload.json"
        original_metadata = _history_native_metadata(temporary)
        subprocess.run(
            ["/usr/bin/ditto", "--hfsCompression", "--noclone", "--nocache",
             "--rsrc", "--extattr", "--acl", "--qtn", str(temporary), str(candidate)],
            check=True, capture_output=True, timeout=30,
        )
        copied = candidate.lstat()
        expected_flags = getattr(original, "st_flags", 0) | getattr(stat, "UF_COMPRESSED", 0x20)
        if (not stat.S_ISREG(copied.st_mode) or copied.st_nlink != 1
                or copied.st_size != original.st_size
                or stat.S_IMODE(copied.st_mode) != stat.S_IMODE(original.st_mode)
                or (copied.st_uid, copied.st_gid) != (original.st_uid, original.st_gid)
                or copied.st_mtime_ns != original.st_mtime_ns
                or getattr(copied, "st_flags", 0) not in (expected_flags, expected_flags | getattr(stat, "UF_TRACKED", 0x40))
                or copied.st_blocks >= original.st_blocks
                or _stream_sha256(candidate) != _stream_sha256(temporary)
                or not _history_native_metadata_matches(original_metadata, _history_native_metadata(candidate), compressed=True)):
            return _history_storage_fallback("compression_declined_or_candidate_rejected")
        with candidate.open("rb") as stream:
            os.fsync(stream.fileno())
        os.replace(candidate, temporary)
        return True
    except (OSError, subprocess.SubprocessError):
        return _history_storage_fallback("native_compression_failed")
    finally:
        if directory is not None:
            shutil.rmtree(directory, ignore_errors=True)


def write_retained_history_exclusive(path: Path, content: bytes, *,
                                     root: Path) -> None:
    """Publish complete retained bytes with the same no-overwrite rule as xb."""
    if not _retained_history_path(path, root=root):
        raise ValueError("retained_history_path_required")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        compress_retained_history_temp(path, temporary, root=root)
        # A concurrent creator wins without any overwrite or exists/replace gap.
        os.link(temporary, path, follow_symlinks=False)
        directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        temporary.unlink(missing_ok=True)
