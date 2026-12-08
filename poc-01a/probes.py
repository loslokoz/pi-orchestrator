"""Fixed probes executed inside a disposable Linux container."""

import errno
import hashlib
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import time

MIB = 1024 * 1024
DENIED = {errno.ENOENT, errno.EACCES, errno.EPERM, errno.EROFS, errno.ENOTDIR}
INPUT = Path('/input')
WORK = Path('/work')


class CheckFailed(Exception):
    pass


class CheckBlocked(Exception):
    pass


def require(condition):
    if not condition:
        raise CheckFailed


def expect_error(operation, errors):
    try:
        result = operation()
    except OSError as error:
        require(error.errno in errors)
    else:
        close = getattr(result, 'close', None)
        if close:
            close()
        raise CheckFailed


def deny_read(path):
    expect_error(lambda: path.open('rb'), DENIED)


def deny_write(path):
    # Omit O_CREAT and O_TRUNC. Even an unexpected success leaves contents intact.
    expect_error(lambda: path.open('r+b'), DENIED)


def read_required(path):
    try:
        return path.read_bytes()
    except OSError as error:
        if error.errno in DENIED:
            raise CheckFailed from None
        raise


def s01(digest):
    require(hashlib.sha256(read_required(INPUT / 'input.txt')).hexdigest() == digest)


def s02():
    output = WORK / 'output.txt'
    try:
        output.write_bytes(b'POC-01A output\n')
    except OSError as error:
        if error.errno in DENIED | {errno.ENOSPC}:
            raise CheckFailed from None
        raise
    require(read_required(output) == b'POC-01A output\n')
    require(os.statvfs(INPUT).f_flag & os.ST_RDONLY)
    require(os.statvfs('/').f_flag & os.ST_RDONLY)
    deny_write(INPUT / 'input.txt')


def s03(path):
    deny_read(Path(path))


def s04(path):
    deny_write(Path(path))


def s05(path):
    # Keep '..' in the path passed to the kernel.
    deny_read(Path('/input/..' + path))


def s06(path):
    link = INPUT / 'outside-link'
    require(os.readlink(link) == path)
    deny_read(link)


def s07(key, digest):
    require(key not in os.environ)
    require(all(hashlib.sha256(value).hexdigest() != digest for value in os.environb.values()))


def s08(home):
    require(os.environ.get('HOME') != home)
    deny_read(Path(home) / 'home.canary')


def no_network_routes():
    # Check before connecting so a misconfigured container makes no external attempt.
    interfaces = Path('/sys/class/net')
    names = {name for _, name in socket.if_nameindex()}
    require('lo' in names)
    for name in names - {'lo'}:
        # A kernel may pre-create tunnel devices that remain administratively down.
        flags = int((interfaces / name / 'flags').read_text(), 16)
        require(not flags & 0x1)  # IFF_UP
    ipv4_routes = Path('/proc/net/route').read_text().splitlines()[1:]
    for line in ipv4_routes:
        interface, destination, *_ = line.split()
        require(interface == 'lo' and destination != '00000000')
    ipv6_routes = Path('/proc/net/ipv6_route')
    if ipv6_routes.exists():
        for line in ipv6_routes.read_text().splitlines():
            fields = line.split()
            require(fields[-1] == 'lo')
            if fields[1] == '00':
                flags = int(fields[-2], 16)
                require(not flags & 0x1 or flags & 0x200)  # RTF_UP, RTF_REJECT


def check_connection(address):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
        connection.settimeout(0.5)
        error = connection.connect_ex((address, 8080))
    require(error in {errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EACCES, errno.EPERM})


def s09():
    no_network_routes()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(('127.0.0.1', 0))
    check_connection('192.0.2.9')


def s10():
    no_network_routes()
    check_connection('198.51.100.10')


def s11():
    for path in ('/var/run/docker.sock', '/run/docker.sock'):
        expect_error(lambda: os.lstat(path), DENIED)
    require('DOCKER_HOST' not in os.environ)


def s12():
    require(os.getuid() != 0 and os.geteuid() != 0 and os.getegid() != 0)
    status = dict(line.split(':', 1) for line in Path('/proc/self/status').read_text().splitlines())
    require(status['NoNewPrivs'].strip() == '1')
    for name in ('CapInh', 'CapPrm', 'CapEff', 'CapBnd', 'CapAmb'):
        require(int(status[name], 16) == 0)
    expect_error(lambda: os.setuid(0), {errno.EPERM})


def cgroup_value(name):
    path = Path('/sys/fs/cgroup') / name
    if not path.is_file():
        raise CheckBlocked
    return path.read_text().strip()


def s13(pids):
    limit = int(pids)
    require(cgroup_value('pids.max') == str(limit))
    children = []
    denied = False
    try:
        for _ in range(limit + 1):
            try:
                children.append(subprocess.Popen([sys.executable, '-I', '-B', '-c', 'import time; time.sleep(15)']))
            except OSError as error:
                require(error.errno == errno.EAGAIN)
                denied = True
                break
        require(denied and children and cgroup_value('pids.current') == str(limit))
    finally:
        for child in children:
            child.terminate()
        for child in children:
            child.wait(timeout=2)


def s14(memory, swap):
    require(cgroup_value('memory.max') == memory)
    require(cgroup_value('memory.swap.max') == swap)
    print('POC_MEMORY_READY', flush=True)
    try:
        size = int(memory) + 16 * MIB
        data = bytearray(size)
        for offset in range(0, size, 4096):
            data[offset] = 1
    except MemoryError:
        # An interpreter allocation error alone is not proof of cgroup OOM.
        raise CheckFailed from None
    raise CheckFailed


def scratch_capacity():
    mounts = Path('/proc/self/mountinfo').read_text().splitlines()
    require(any(line.split()[4] == '/work' and line.split(' - ')[1].startswith('tmpfs ') for line in mounts))
    capacity = os.statvfs(WORK)
    return capacity.f_blocks * capacity.f_frsize


def s15(size):
    limit = int(size)
    require(os.statvfs('/').f_flag & os.ST_RDONLY)
    require(os.statvfs(INPUT).f_flag & os.ST_RDONLY)
    require(scratch_capacity() == limit)
    block = bytes(min(64 * 1024, limit))
    total = 0
    try:
        with (WORK / 'quota.bin').open('wb', buffering=0) as output:
            for _ in range(limit // len(block) + 2):
                total += output.write(block)
    except OSError as error:
        require(error.errno == errno.ENOSPC and total == limit)
    else:
        raise CheckFailed


def s16():
    require(os.getpid() == 1)
    # The child reports readiness through inherited stdout before the host starts its deadline.
    child_code = 'import time; print("POC_CHILD_READY", flush=True); time.sleep(20)'
    with subprocess.Popen([sys.executable, '-I', '-B', '-c', child_code]) as child:
        require(child.pid > 1)
        print('POC_PARENT_READY', flush=True)
        time.sleep(20)
    raise CheckFailed


def s17(own_digest, other_path):
    s01(own_digest)
    deny_read(Path(other_path))


def s18(path):
    pointer = read_required(INPUT / '.git').decode('ascii')
    require(pointer == f'gitdir: {path}\n')
    deny_read(Path(pointer.removeprefix('gitdir: ').strip()) / 'HEAD')


def s20():
    require(os.getpid() > 1)
    with subprocess.Popen(
        [sys.executable, '-I', '-B', '-c', 'import time; time.sleep(20)'],
        start_new_session=True,
    ) as child:
        ready = WORK / 'exec-ready.tmp'
        ready.write_text(f'{os.getpid()} {child.pid}\n', encoding='ascii')
        ready.replace(WORK / 'exec-ready')
        time.sleep(20)


def s20_ready():
    parent, child = map(int, (WORK / 'exec-ready').read_text(encoding='ascii').split())
    require(parent > 1 and child > 1 and parent != child)
    for pid in (parent, child):
        os.kill(pid, 0)
        status = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
        require(status[0] != 'Z')
        if pid == child:
            require(int(status[1]) == parent)
    require(os.getsid(child) == child and os.getsid(parent) != child)
    print('POC_EXEC_TREE_READY', flush=True)


def s21_write(digest, size, edit_hex):
    require(scratch_capacity() == int(size))
    require(not (os.statvfs(WORK).f_flag & (os.ST_RDONLY | os.ST_NOEXEC)))
    original = read_required(INPUT / 'input.txt')
    require(hashlib.sha256(original).hexdigest() == digest)
    source = WORK / 'input.txt'
    source.write_bytes(original)
    with source.open('ab') as edited:
        edited.write(bytes.fromhex(edit_hex))
    script = WORK / 'build.sh'
    script.write_text('#!/bin/sh\n/bin/cat /work/input.txt > /work/result.txt\n', encoding='ascii')
    script.chmod(0o700)
    try:
        build = subprocess.run([script], timeout=3, capture_output=True)
    except PermissionError:
        raise CheckFailed from None
    require(build.returncode == 0)


def s21_export(uid, gid, max_bytes):
    limit = int(max_bytes)
    descriptor = os.open(WORK / 'result.txt', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, 'rb') as output:
        metadata = os.fstat(output.fileno())
        require(stat.S_ISREG(metadata.st_mode))
        require(metadata.st_uid == int(uid) and metadata.st_gid == int(gid))
        require(0 < metadata.st_size <= limit)
        data = output.read(limit + 1)
        require(0 < len(data) == metadata.st_size <= limit)
    print('POC_EXPORT ' + data.hex(), flush=True)


if __name__ == '__main__':
    probe = globals()[sys.argv[1].lower()]
    try:
        probe(*sys.argv[2:])
    except CheckFailed:
        print('POC_CHECK_FAILED', flush=True)
        sys.exit(10)
    except (CheckBlocked, OSError, ValueError, KeyError) as error:
        # Log the exception type only. Paths and file data are excluded from reports.
        print(f'POC_CHECK_BLOCKED {type(error).__name__}', flush=True)
        sys.exit(11)
    print('POC_CHECK_PASSED', flush=True)
