"""Promote a verified site tree on the destination filesystem."""
import ctypes
import errno
import os
from pathlib import Path
import shutil
import sys
import tempfile


def _exchange(left, right):
    """Use an atomic directory exchange when supported by Linux and the volume."""
    if not sys.platform.startswith('linux'):
        return False
    rename = getattr(ctypes.CDLL(None, use_errno=True), 'renameat2', None)
    if rename is None:
        return False
    at_fdcwd, rename_exchange = -100, 2
    if rename(at_fdcwd, os.fsencode(left), at_fdcwd, os.fsencode(right), rename_exchange) == 0:
        return True
    error = ctypes.get_errno()
    if error in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP):
        return False
    raise OSError(error, os.strerror(error), right)


def promote(site, destination):
    """Replace only an empty directory or an earlier build. Keep the old tree on failure."""
    site, destination = Path(site), Path(destination)
    if destination.is_symlink():
        raise ValueError(f'refusing to replace symlink {destination}')
    if not destination.exists() or not any(destination.iterdir()):
        site.replace(destination)
        return
    if not all((destination / name).is_file() for name in ('index.html', 'outlets.json', '_worker.js')):
        raise ValueError(f'refusing to replace a non-site directory: {destination}')
    if _exchange(site, destination):
        # The old site now lives in the caller's temporary staging directory.
        return
    # Portable fallback for filesystems without atomic exchange. Keep the backup
    # outside staging so it survives cleanup even if restoring it fails.
    previous = Path(tempfile.mkdtemp(dir=destination.parent, prefix='.previous-'))
    destination.replace(previous)
    try:
        site.replace(destination)
    except BaseException:
        previous.replace(destination)
        raise
    shutil.rmtree(previous)
