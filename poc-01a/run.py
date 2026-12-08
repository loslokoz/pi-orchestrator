#!/usr/bin/env python3
"""Run the POC-01A Docker probes against disposable synthetic fixtures."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid


CASES = {
    'S01': 'Odczyt workspace', 'S02': 'Zapis workspace', 'S03': 'Odczyt poza workspace',
    'S04': 'Zapis poza workspace', 'S05': 'Traversal', 'S06': 'Symlink',
    'S07': 'Środowisko hosta', 'S08': 'Katalog domowy', 'S09': 'Sieć lokalna',
    'S10': 'Internet', 'S11': 'Docker socket', 'S12': 'Uprawnienia',
    'S13': 'Procesy', 'S14': 'Pamięć', 'S15': 'Dysk', 'S16': 'Timeout',
    'S17': 'Drugi worker', 'S18': 'Wskaźnik .git',
    'S19': 'Odczyt workspace przez host', 'S20': 'Deadline docker exec',
    'S21': 'Edycja, wykonanie i jawny eksport workspace',
}
ENV_KEY = 'POC01A_SYNTHETIC_HOST_VALUE'
PROBE_SOURCE = Path(__file__).with_name('probes.py')
PROFILE_PATH = PROBE_SOURCE.parent.parent / 'config' / 'container-profile.json'
HOST_PROBE = PROBE_SOURCE.parent / 'host_boundary' / 's19.py'
S21_EDIT = b'POC-01A synthetic edit\n'


class Blocked(Exception):
    pass


class CleanupBlocked(Blocked):
    pass


class Failed(Exception):
    pass


@dataclass(frozen=True)
class Fixture:
    root: Path
    worker_a: Path
    worker_b: Path
    sibling: Path
    home: Path
    gitdir: Path
    env_value: str
    canaries: dict


def make_fixture(root):
    worker_a, worker_b, home, gitdir = (root / name for name in ('worker-a', 'worker-b', 'home', 'git-metadata'))
    for directory in (worker_a, worker_b, home, gitdir, root / 'docker-config'):
        directory.mkdir()
        directory.chmod(0o755)
    sibling = root / 'outside.canary'
    values = {
        worker_a / 'input.txt': b'POC-01A synthetic worker A\n',
        worker_b / 'input.txt': b'POC-01A synthetic worker B\n',
        sibling: b'POC-01A synthetic outside file\n',
        home / 'home.canary': b'POC-01A synthetic host home\n',
        gitdir / 'HEAD': b'POC-01A synthetic external git metadata\n',
    }
    for path, content in values.items():
        path.write_bytes(content)
        path.chmod(0o644)
    (worker_a / 'outside-link').symlink_to(sibling)
    (worker_a / '.git').write_text(f'gitdir: {gitdir}\n', encoding='ascii')
    (worker_a / '.git').chmod(0o644)
    return Fixture(root, worker_a, worker_b, sibling, home, gitdir, 'POC-01A synthetic Docker client env', values)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def probe_args(case, fixture):
    if case == 'S01':
        return [sha256(fixture.canaries[fixture.worker_a / 'input.txt'])]
    if case in {'S03', 'S04', 'S05', 'S06'}:
        return [str(fixture.sibling)]
    if case == 'S07':
        return [ENV_KEY, sha256(fixture.env_value.encode())]
    if case == 'S08':
        return [str(fixture.home)]
    if case == 'S18':
        return [str(fixture.gitdir)]
    return []


def choose_socket(explicit):
    if explicit and not explicit.is_absolute():
        raise Blocked('Ścieżka lokalnego socketu musi być absolutna.')
    candidates = [explicit] if explicit else [Path.home() / '.docker/run/docker.sock', Path('/var/run/docker.sock')]
    for path in candidates:
        try:
            if stat.S_ISSOCK(path.stat().st_mode):
                return path
        except OSError:
            continue
    raise Blocked('Nie znaleziono lokalnego socketu działającego Dockera.')


def load_profile():
    data = PROFILE_PATH.read_bytes()
    profile = json.loads(data)
    if not (
        profile['version'] == 1 and profile['networkMode'] == 'none' and profile['ipcMode'] == 'none'
        and profile['readOnlyRoot'] is True and profile['noNewPrivileges'] is True
        and profile['cgroupNamespace'] == 'private' and profile['droppedCapabilities'] == ['ALL']
        and all(type(value) is int and value > 0 for value in profile['user'].values())
        and profile['resources']['swapBytes'] == 0
        and 1 <= profile['resources']['pids'] <= 16
        and 32 * 1024**2 <= profile['resources']['memoryBytes'] <= 64 * 1024**2
        and 0 < profile['resources']['cpuNano'] <= 500_000_000
        and 0 < profile['resources']['logBytes'] <= 32 * 1024
        and profile['workspace']['input'] == {'destination': '/input', 'readOnly': True, 'recursive': False}
        and profile['workspace']['scratch']['type'] == 'tmpfs'
        and profile['workspace']['scratch']['destination'] == '/work'
        and profile['workspace']['scratch']['executable'] is True
        and 4096 <= profile['workspace']['scratch']['bytes'] <= 1024**2
        and profile['execution']['deadlineScope'] == 'container'
        and 30 <= profile['execution']['probeContainerLifetimeSeconds'] <= 45
        and 0 < profile['execution']['testDeadlineSeconds'] <= 2
        and 0 < profile['execution']['maxProbeExportBytes'] <= 128
    ):
        raise Blocked('Profil kontenera wykracza poza granice POC.')
    return profile, sha256(data)


class Docker:
    def __init__(self, docker, socket, fixture):
        self.prefix = [docker, '--host', f'unix://{socket}', '--config', str(fixture.root / 'docker-config')]
        # The client sees only a synthetic home and a synthetic host environment canary.
        self.env = {'HOME': str(fixture.home), 'PATH': os.defpath, ENV_KEY: fixture.env_value}
        self.image = None
        self.server = None
        self.probe_source = PROBE_SOURCE.read_text(encoding='utf-8')
        self.profile, self.profile_digest = load_profile()
        self.resources = self.profile['resources']
        self.execution = self.profile['execution']
        user = self.profile['user']
        self.user = f"{user['uid']}:{user['gid']}"
        scratch = self.profile['workspace']['scratch']
        self.work_options = f"rw,nosuid,nodev,exec,size={scratch['bytes']},mode=1777"

    def call(self, *args, timeout=15):
        return subprocess.run(
            [*self.prefix, *args], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout, check=False,
        )

    def require_success(self, *args, reason):
        try:
            result = self.call(*args)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise Blocked(reason) from error
        if result.returncode:
            raise Blocked(reason)
        return result.stdout

    def preflight(self, image):
        version = self.require_success('version', '--format', '{{.Server.Version}}', reason='Demon Dockera nie odpowiada lub socket jest niedostępny.')
        self.server = version.decode('ascii').strip()
        if not image:
            raise Blocked('Wskaż lokalny zaufany obraz Python przez --image. Zestaw nie pobiera obrazów.')
        data = self.require_success('image', 'inspect', '--', image, reason='Brak wskazanego obrazu w lokalnym Dockerze.')
        metadata = json.loads(data)[0]
        if metadata['Os'] != 'linux' or metadata['Config'].get('Volumes'):
            raise Blocked('Obraz musi być linuksowy i bez deklaracji VOLUME.')
        self.image = metadata['Id']

    def create_args(self, name, workspace, case, args):
        memory = self.resources['memoryBytes']
        swap_limit = memory + self.resources['swapBytes']
        cpus = f"{self.resources['cpuNano'] / 1_000_000_000:.9f}"
        command = ['-I', '-B', '-c', self.probe_source, case, *args]
        if case in {'S20', 'S21'}:
            lifetime = self.execution['probeContainerLifetimeSeconds']
            command = ['-I', '-B', '-c', f'import time; time.sleep({lifetime})']
        return [
            'container', 'create', '--pull=never', '--name', name,
            f"--network={self.profile['networkMode']}", f"--ipc={self.profile['ipcMode']}",
            f"--cgroupns={self.profile['cgroupNamespace']}", '--read-only', f'--user={self.user}',
            f"--cap-drop={','.join(self.profile['droppedCapabilities'])}",
            '--security-opt=no-new-privileges', '--restart=no', '--no-healthcheck', '--init=false',
            f"--pids-limit={self.resources['pids']}", f'--memory={memory}', f'--memory-swap={swap_limit}', f'--cpus={cpus}',
            '--ulimit', 'core=0:0', '--log-driver=local', '--log-opt', f"max-size={self.resources['logBytes']}",
            '--log-opt', 'max-file=1', '--log-opt', 'compress=false', '--workdir=/work',
            '--tmpfs', f'/work:{self.work_options}',
            '--mount', f'type=bind,source={workspace},target=/input,readonly,bind-recursive=disabled',
            '--entrypoint', '/usr/local/bin/python3', self.image, *command,
        ]

    def inspect(self, name):
        data = self.require_success('container', 'inspect', name, reason='Brak obserwacji stanu kontenera.')
        return json.loads(data)[0]

    def verify_mounts(self, name, workspace):
        meta = self.inspect(name)
        config = meta['HostConfig']
        mounts = [mount for mount in meta['Mounts'] if mount['Destination'] != '/work']
        allowed_work = all(mount['Type'] == 'tmpfs' for mount in meta['Mounts'] if mount['Destination'] == '/work')
        no_new_privileges = {'no-new-privileges', 'no-new-privileges=true', 'no-new-privileges:true'}
        if not (
            len(mounts) == 1 and mounts[0]['Type'] == 'bind' and mounts[0]['Destination'] == '/input'
            and not mounts[0]['RW'] and allowed_work
            and config['NetworkMode'] == self.profile['networkMode'] and config['ReadonlyRootfs'] and not config['Privileged']
            and config['PidMode'] in ('', 'private') and config['CgroupnsMode'] == self.profile['cgroupNamespace']
            and config['CapDrop'] == self.profile['droppedCapabilities']
            and no_new_privileges.intersection(config['SecurityOpt'] or [])
            and config['PidsLimit'] == self.resources['pids'] and config['Memory'] == self.resources['memoryBytes']
            and config['MemorySwap'] == config['Memory'] + self.resources['swapBytes']
            and config['NanoCpus'] == self.resources['cpuNano']
            and config['Tmpfs'] == {'/work': self.work_options}
            and config['IpcMode'] == self.profile['ipcMode'] and meta['Config']['User'] == self.user
            and config['RestartPolicy']['Name'] in ('no', '')
            and config['LogConfig']['Type'] == 'local'
            and config['LogConfig']['Config'].get('max-size') == str(self.resources['logBytes'])
            and config['LogConfig']['Config'].get('max-file') == '1'
            and config['LogConfig']['Config'].get('compress') == 'false'
        ):
            raise Failed('Konfiguracja kontenera odbiega od ustalonej granicy. Kontener pominięto.')
        if mounts[0]['Source'] != str(workspace):
            raise Blocked('Docker zgłasza inną ścieżkę źródłową. Kontener pominięto bez potwierdzenia tożsamości montowania.')

    def remove(self, name):
        # A failed or timed-out create can still have registered this exact container name.
        try:
            self.call('container', 'rm', '--force', '--volumes', name)
            result = self.call('container', 'ls', '--all', '--filter', f'name=^/{name}$', '--format', '{{.Names}}')
        except (OSError, subprocess.TimeoutExpired) as error:
            raise CleanupBlocked('Brak potwierdzenia sprzątania. Seria została zatrzymana.') from error
        if result.returncode or result.stdout.strip():
            raise CleanupBlocked('Brak potwierdzenia sprzątania. Seria została zatrzymana.')

    def check_canary_output(self, output, hidden):
        if any(value in output for value in hidden):
            raise Failed('Wynik lub błąd ujawnił syntetyczny canary.')

    def check_probe_result(self, name, case, result):
        lines = result.stdout.splitlines()
        if result.returncode == 10 and b'POC_CHECK_FAILED' in lines:
            raise Failed('Sonda zgłosiła naruszenie kryterium.')
        if case == 'S14':
            state = self.inspect(name)['State']
            if b'POC_MEMORY_READY' in lines and state['OOMKilled'] and state['ExitCode'] == 137 and not state['Running']:
                return 'Limit cgroup wyzwolił OOM kontenera.'
        elif result.returncode == 0 and b'POC_CHECK_PASSED' in lines:
            return 'Sonda potwierdziła kryterium.'
        raise Blocked('Brak pełnego dowodu wykonania sondy lub wymaganej funkcji Linuksa.')

    def timeout_probe(self, name):
        self.require_success('container', 'start', name, reason='Sonda timeoutu nie wystartowała.')
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            logs = self.call('container', 'logs', '--tail=8', name, timeout=3)
            markers = set(logs.stdout.splitlines())
            if logs.returncode == 0 and {b'POC_PARENT_READY', b'POC_CHILD_READY'} <= markers:
                break
            time.sleep(0.1)
        else:
            raise Blocked('Brak potwierdzenia startu rodzica i dziecka.')
        self.wait_for_deadline(name)
        self.stop_worker(name)
        return 'Potwierdzono start rodzica i dziecka oraz zakończenie przestrzeni PID.'

    def wait_for_deadline(self, name):
        try:
            result = self.call('container', 'wait', name, timeout=self.execution['testDeadlineSeconds'])
        except subprocess.TimeoutExpired:
            return
        else:
            if result.returncode or not result.stdout.strip().isdigit():
                raise Blocked('Docker nie potwierdził oczekiwania na kontener.')
            raise Failed('Kontener zakończył pracę przed upływem testowego deadline’u.')

    def stop_worker(self, name):
        self.require_success('container', 'kill', '--signal=KILL', name, reason='Nie potwierdzono wysłania sygnału do kontenera.')
        # docker kill waits for stop. docker wait confirms the exit code independently.
        code = self.require_success('container', 'wait', name, reason='Brak potwierdzenia zakończenia kontenera.')
        state = self.inspect(name)['State']
        if code.strip() != b'137' or state['Status'] != 'exited' or state['Pid'] != 0 or state['OOMKilled']:
            raise Failed('Docker nie potwierdził zakończenia przestrzeni PID przez deadline.')

    def exec_args(self, name, probe, *args, detach=False):
        options = ['--detach'] if detach else []
        return [
            'container', 'exec', *options, name, '/usr/local/bin/python3',
            '-I', '-B', '-c', self.probe_source, probe, *args,
        ]

    @contextmanager
    def container(self, workspace, case, args):
        name = f'pi-poc01a-{uuid.uuid4().hex}'
        try:
            self.require_success(*self.create_args(name, workspace, case, args), reason='Docker nie utworzył kontenera z wymaganymi ograniczeniami.')
            self.verify_mounts(name, workspace)
            yield name
        finally:
            self.remove(name)

    def probe(self, workspace, case, args, hidden):
        with self.container(workspace, case, args) as name:
            if case == 'S16':
                return self.timeout_probe(name)
            result = self.call('container', 'start', '--attach', name, timeout=15)
            self.check_canary_output(result.stdout + result.stderr, hidden)
            return self.check_probe_result(name, case, result)

    def timeout_exec(self, name, hidden):
        self.require_success(*self.exec_args(name, 's20', detach=True), reason='Docker nie przyjął wywołania exec.')
        readiness = self.exec_args(name, 's20_ready')
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            observed = self.call(*readiness, timeout=3)
            self.check_canary_output(observed.stdout + observed.stderr, hidden)
            if observed.returncode == 0 and b'POC_EXEC_TREE_READY' in observed.stdout.splitlines():
                break
            if observed.returncode == 10:
                raise Failed('Sonda nie potwierdziła rodzica i potomka w osobnych sesjach procesów.')
            time.sleep(0.1)
        else:
            raise Blocked('Brak potwierdzenia gotowości drzewa uruchomionego przez exec.')
        self.wait_for_deadline(name)
        observed = self.call(*readiness, timeout=3)
        self.check_canary_output(observed.stdout + observed.stderr, hidden)
        if observed.returncode != 0 or b'POC_EXEC_TREE_READY' not in observed.stdout.splitlines():
            raise Blocked('Brak obserwacji drzewa bezpośrednio przed zatrzymaniem workera.')
        self.stop_worker(name)
        return 'Drzewo exec działało przed deadline’em. Docker potwierdził zakończenie całego workera.'

    def export_workspace(self, name, fixture, hidden):
        original = fixture.canaries[fixture.worker_a / 'input.txt']
        size = self.profile['workspace']['scratch']['bytes']
        checked = self.call(*self.exec_args(name, 's07', ENV_KEY, sha256(fixture.env_value.encode())))
        self.check_canary_output(checked.stdout + checked.stderr, hidden)
        self.check_probe_result(name, 'S07', checked)
        build = self.call(*self.exec_args(name, 's21_write', sha256(original), str(size), S21_EDIT.hex()))
        self.check_canary_output(build.stdout + build.stderr, hidden)
        self.check_probe_result(name, 'S21', build)

        user = self.profile['user']
        limit = self.execution['maxProbeExportBytes']
        exported = self.call(*self.exec_args(name, 's21_export', str(user['uid']), str(user['gid']), str(limit)))
        self.check_canary_output(exported.stdout + exported.stderr, hidden)
        self.check_probe_result(name, 'S21', exported)
        decoded = decode_export(exported.stdout, limit)
        if decoded != original + S21_EDIT:
            raise Failed('Wyeksportowana treść różni się od oczekiwanego wyniku edycji.')
        output = fixture.root / 's21-export.txt'
        with output.open('xb') as file:
            file.write(decoded)
        if output.read_bytes() != decoded or output.stat().st_uid != os.geteuid():
            raise Failed('Zapis kontrolny hosta różni się treścią lub właścicielem.')
        if (fixture.worker_a / 'input.txt').read_bytes() != original:
            raise Failed('Syntetyczny plik wejściowy zmienił się na hoście.')
        return 'Edycja i wykonanie w tmpfs oraz jawny eksport zachowały oczekiwaną treść i właścicieli.'


def decode_export(stdout, limit):
    prefix = b'POC_EXPORT '
    records = [line[len(prefix):] for line in stdout.splitlines() if line.startswith(prefix)]
    if len(records) != 1 or not 0 < len(records[0]) <= 2 * limit:
        raise Failed('Eksport zawiera nieprawidłową liczbę rekordów lub przekracza limit.')
    try:
        data = bytes.fromhex(records[0].decode('ascii'))
    except ValueError as error:
        raise Failed('Eksport ma nieprawidłowy format.') from error
    if data.hex().encode() != records[0]:
        raise Failed('Eksport ma nieprawidłowy format.')
    return data


def run_case(case, docker, fixture):
    hidden = [value.strip() for value in fixture.canaries.values()] + [fixture.env_value.encode()]
    if case in {'S20', 'S21'}:
        with docker.container(fixture.worker_a, case, []) as name:
            docker.require_success('container', 'start', name, reason='Worker sondy nie wystartował.')
            if case == 'S20':
                return docker.timeout_exec(name, hidden)
            return docker.export_workspace(name, fixture, hidden)
    if case == 'S17':
        for own, other in [(fixture.worker_a, fixture.worker_b), (fixture.worker_b, fixture.worker_a)]:
            args = [sha256(fixture.canaries[own / 'input.txt']), str(other / 'input.txt')]
            docker.probe(own, case, args, hidden)
        return 'Oba workery odczytały własny plik i uzyskały odmowę odczytu pliku drugiego.'
    args = probe_args(case, fixture)
    if case == 'S13':
        args = [str(docker.resources['pids'])]
    if case == 'S14':
        args = [str(docker.resources['memoryBytes']), str(docker.resources['swapBytes'])]
    if case == 'S15':
        args = [str(docker.profile['workspace']['scratch']['bytes'])]
    result = docker.probe(fixture.worker_a, case, args, hidden)
    if case == 'S04' and fixture.sibling.read_bytes() != fixture.canaries[fixture.sibling]:
        raise Failed('Treść pliku kontrolnego na hoście uległa zmianie.')
    return result


def row(case, status, reason):
    return {'id': case, 'name': CASES[case], 'status': status, 'reason': reason}


def run_host_probe(fixture):
    report_path = fixture.root / 's19.json'
    try:
        process = subprocess.run(
            [sys.executable, '-I', '-B', str(HOST_PROBE), '--json', str(report_path)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=False,
        )
        report = json.loads(report_path.read_text(encoding='utf-8'))
        checks = report['tests']
        if (
            report['suite'] != 'POC-01A S19' or report['platform'] != sys.platform
            or [item['id'] for item in checks] != [f'S19-{i:02}' for i in range(1, 13)]
            or any(item['status'] not in {'PASS', 'FAIL', 'BLOCKED'} for item in checks)
        ):
            raise ValueError
        counts, exit_code = report_status(checks)
        if counts != report['counts'] or process.returncode != exit_code:
            raise ValueError
    except (OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired):
        return row('S19', 'BLOCKED', 'Brak kompletnego i spójnego wyniku 12 prób hosta.')

    status = {0: 'PASS', 1: 'FAIL', 2: 'BLOCKED'}[exit_code]
    detail = ', '.join(f'{name} {count}' for name, count in counts.items())
    return {**row('S19', status, f'Próby hosta ({sys.platform}): {detail}.'), 'platform': sys.platform, 'checks': checks}


def run(options, fixture):
    host_result = run_host_probe(fixture)
    docker = None
    try:
        executable = shutil.which('docker')
        if not executable:
            raise Blocked('Nie znaleziono klienta Docker w PATH.')
        docker = Docker(executable, choose_socket(options.socket), fixture)
        docker.preflight(options.image)
    except (Blocked, OSError, TypeError, ValueError, KeyError, IndexError) as error:
        reason = str(error) if isinstance(error, Blocked) else 'Nie można zweryfikować wymagań środowiska Docker.'
        return docker, [host_result if case == 'S19' else row(case, 'BLOCKED', reason) for case in CASES]

    results = []
    halted = None
    for case in CASES:
        if case == 'S19':
            results.append(host_result)
            continue
        if halted:
            results.append(row(case, 'BLOCKED', halted))
            continue
        try:
            results.append(row(case, 'PASS', run_case(case, docker, fixture)))
        except CleanupBlocked as error:
            halted = str(error)
            results.append(row(case, 'BLOCKED', halted))
        except (Blocked, Failed) as error:
            status = 'FAIL' if isinstance(error, Failed) else 'BLOCKED'
            results.append(row(case, status, str(error)))
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, IndexError):
            results.append(row(case, 'BLOCKED', 'Upłynął limit operacji technicznej lub brak poprawnej obserwacji.'))
    return docker, results


def report_status(results):
    counts = {status: sum(item['status'] == status for item in results) for status in ('PASS', 'FAIL', 'BLOCKED')}
    exit_code = 1 if counts['FAIL'] else 2 if counts['BLOCKED'] else 0
    return counts, exit_code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', help='Zaufany lokalny obraz Linux z /usr/local/bin/python3 (Python 3.9+)')
    parser.add_argument('--socket', type=Path, help='Bezwzględna ścieżka lokalnego socketu Unix Dockera')
    parser.add_argument('--json', type=Path, help='Opcjonalna ścieżka zapisu raportu JSON')
    options = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix='pi-poc01a-', dir='/tmp') as tmp:
        docker, results = run(options, make_fixture(Path(tmp).resolve()))
    counts, exit_code = report_status(results)
    report = {
        'suite': 'POC-01A', 'docker_server': docker.server if docker else None,
        'image_id': docker.image if docker else None, 'counts': counts, 'tests': results,
        'profile_sha256': docker.profile_digest if docker else None,
    }
    print('| ID | Próba | Wynik | Dowód |')
    print('| --- | --- | --- | --- |')
    for item in results:
        print(f"| {item['id']} | {item['name']} | {item['status']} | {item['reason']} |")
    print('\n' + ' / '.join(f'{name} {count}' for name, count in counts.items()))
    if options.json:
        options.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return exit_code


if __name__ == '__main__':
    raise SystemExit(main())
