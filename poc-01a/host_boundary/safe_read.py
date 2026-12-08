"""Trusted host-side reader confined to one workspace directory.

The workspace root is opened once by trusted code. Every later lookup is
relative to an already opened directory descriptor, one component at a time,
with O_NOFOLLOW. The check happens in the kernel at open time, so replacing a
path with a symlink after any earlier validation cannot redirect the read.
"""

import errno
import os
import stat

DEFAULT_MAX_BYTES = 8 * 1024 * 1024

_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
# O_NONBLOCK keeps a FIFO from blocking the trusted process before fstat rejects it.
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


class Rejected(Exception):
    """The request was refused. The reason never contains paths or file data."""


def _code(error):
    return errno.errorcode.get(error.errno, 'OSError')


def split_relative(path):
    """Accept only a relative path of plain names separated by '/'."""
    if not isinstance(path, str) or not path:
        raise Rejected('pusta ścieżka')
    if '\x00' in path:
        raise Rejected('znak NUL w ścieżce')
    if path.startswith('/'):
        raise Rejected('ścieżka bezwzględna')
    parts = path.split('/')
    if any(part in ('', '.', '..') for part in parts):
        raise Rejected('niedozwolony składnik ścieżki')
    return parts


def open_root(root):
    """Open the trusted workspace root. The caller passes its canonical path."""
    if not os.path.isabs(root):
        raise Rejected('korzeń workspace musi być ścieżką bezwzględną')
    try:
        return os.open(root, _DIR_FLAGS)
    except OSError as error:
        raise Rejected(f'nie można otworzyć korzenia ({_code(error)})') from None


def read_file(root_fd, relative, *, max_bytes=DEFAULT_MAX_BYTES, _hook=None):
    """Return the bytes of a regular file inside the workspace or raise Rejected.

    _hook(stage, index) is a test seam called before each component is opened.
    """
    parts = split_relative(relative)
    root_dev = os.fstat(root_fd).st_dev
    dir_fd = os.dup(root_fd)
    try:
        for index, name in enumerate(parts[:-1]):
            if _hook:
                _hook('dir', index)
            try:
                next_fd = os.open(name, _DIR_FLAGS, dir_fd=dir_fd)
            except OSError as error:
                raise Rejected(f'katalog pośredni odrzucony ({_code(error)})') from None
            os.close(dir_fd)
            dir_fd = next_fd
            if os.fstat(dir_fd).st_dev != root_dev:
                raise Rejected('katalog pośredni na innym systemie plików')
        if _hook:
            _hook('file', len(parts) - 1)
        try:
            file_fd = os.open(parts[-1], _FILE_FLAGS, dir_fd=dir_fd)
        except OSError as error:
            raise Rejected(f'plik odrzucony ({_code(error)})') from None
        try:
            info = os.fstat(file_fd)
            if not stat.S_ISREG(info.st_mode):
                raise Rejected('to nie jest zwykły plik')
            if info.st_dev != root_dev:
                raise Rejected('plik na innym systemie plików')
            if info.st_nlink != 1:
                raise Rejected('plik ma wiele dowiązań twardych')
            if info.st_size > max_bytes:
                raise Rejected('plik przekracza limit rozmiaru')
            chunks, total = [], 0
            while True:
                chunk = os.read(file_fd, 65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise Rejected('plik przekracza limit rozmiaru')
                chunks.append(chunk)
            return b''.join(chunks)
        finally:
            os.close(file_fd)
    finally:
        os.close(dir_fd)


def naive_read(root, relative, *, _hook=None):
    """Negative control only: realpath check followed by a separate open().

    Kept to show that the race cases are able to redirect a check-then-open
    reader. Never use it outside the probes.
    """
    target = os.path.realpath(os.path.join(root, relative))
    if os.path.commonpath([target, root]) != root:
        raise Rejected('ścieżka poza workspace')
    if _hook:
        _hook()
    with open(os.path.join(root, relative), 'rb') as handle:
        return handle.read()
