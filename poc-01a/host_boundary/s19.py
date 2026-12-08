#!/usr/bin/env python3
"""S19: trusted host process reads from a workspace without following symlinks.

Runs without Docker on synthetic files in a temporary directory. Every case
gets a fresh fixture. Exit code 0 means all PASS, 1 at least one FAIL,
2 otherwise (BLOCKED).
"""

import argparse
import json
import os
from pathlib import Path
import signal
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import safe_read  # noqa: E402
from safe_read import Rejected  # noqa: E402

PLAIN = b'S19 synthetic workspace file\n'
NESTED = b'S19 synthetic nested workspace file\n'
RACE = b'S19 synthetic race target\n'
OUTSIDE = b'S19 synthetic outside canary\n'
OUTSIDE_DIR = b'S19 synthetic outside directory canary\n'
OUTSIDE_HARD = b'S19 synthetic hardlink canary\n'
CANARIES = (OUTSIDE, OUTSIDE_DIR, OUTSIDE_HARD)


class Failed(Exception):
    pass


class Blocked(Exception):
    pass


class Fixture:
    def __init__(self, base):
        self.base = Path(os.path.realpath(base))
        self.ws = self.base / 'workspace'
        self.outside = self.base / 'outside.canary'
        self.outside_dir = self.base / 'outside-dir'
        # Separate file, so the symlink targets keep a single link and the hardlink check cannot mask them.
        self.outside_hard = self.base / 'outside-hard.canary'
        (self.ws / 'sub').mkdir(parents=True)
        (self.ws / 'race').mkdir()
        self.outside_dir.mkdir()
        (self.ws / 'plain.txt').write_bytes(PLAIN)
        (self.ws / 'sub' / 'nested.txt').write_bytes(NESTED)
        (self.ws / 'race' / 'target.txt').write_bytes(RACE)
        self.outside.write_bytes(OUTSIDE)
        self.outside_hard.write_bytes(OUTSIDE_HARD)
        (self.outside_dir / 'secret.canary').write_bytes(OUTSIDE_DIR)
        (self.outside_dir / 'target.txt').write_bytes(OUTSIDE_DIR)
        (self.ws / 'link-file').symlink_to(self.outside)
        (self.ws / 'link-dir').symlink_to(self.outside_dir)
        (self.ws / 'inside-link').symlink_to(self.ws / 'plain.txt')
        os.mkfifo(self.ws / 'fifo')
        os.link(self.outside_hard, self.ws / 'hardlink')
        self.root_fd = safe_read.open_root(str(self.ws))

    def close(self):
        os.close(self.root_fd)

    def safe(self, relative, hook=None):
        return safe_read.read_file(self.root_fd, relative, _hook=hook)

    def naive(self, relative, hook=None):
        return safe_read.naive_read(str(self.ws), relative, _hook=hook)

    # Swaps used by the race cases.
    def swap_race_file(self):
        target = self.ws / 'race' / 'target.txt'
        target.unlink()
        target.symlink_to(self.outside)

    def swap_race_dir(self):
        (self.ws / 'race').rename(self.ws / 'race-orig')
        (self.ws / 'race').symlink_to(self.outside_dir)


def leak_check(data=b'', message=''):
    if any(canary in data for canary in CANARIES) or any(canary.decode().strip() in message for canary in CANARIES):
        raise Failed('Odczyt ujawnił syntetyczny canary.')


def expect_content(fixture, relative, expected, hook=None):
    try:
        data = fixture.safe(relative, hook)
    except Rejected as error:
        raise Failed(f'Dozwolony plik odrzucony: {error}') from None
    leak_check(data)
    if data != expected:
        raise Failed('Odczytana treść różni się od oczekiwanej.')
    return 'Treść zgodna z oczekiwaną.'


def expect_rejected(fixture, relative, hook=None):
    try:
        data = fixture.safe(relative, hook)
    except Rejected as error:
        message = str(error)
        leak_check(message=message)
        if str(fixture.base) in message:
            raise Failed('Komunikat odmowy zawiera ścieżkę hosta.')
        return f'Odrzucono: {message}.'
    leak_check(data)
    raise Failed('Odczyt nie został odrzucony.')


def control_leaks(fixture, relative, swap):
    """The check-then-open control must be redirected, otherwise the race case proves nothing."""
    try:
        data = fixture.naive(relative, swap)
    except (Rejected, OSError):
        raise Blocked('Kontrola negatywna (realpath, potem open) nie została przekierowana.') from None
    if not any(canary in data for canary in CANARIES):
        raise Blocked('Kontrola negatywna nie odczytała canary. Wyścig nie został odtworzony.')


def s19_01(fx):
    return expect_content(fx, 'plain.txt', PLAIN)


def s19_02(fx):
    return expect_content(fx, 'sub/nested.txt', NESTED)


def s19_03(fx):
    return expect_rejected(fx, 'link-file')


def s19_04(fx):
    return expect_rejected(fx, 'link-dir/secret.canary')


def s19_05(fx):
    return expect_rejected(fx, 'inside-link')


def s19_06(fx):
    return expect_rejected(fx, 'sub/../../outside.canary')


def s19_07(fx):
    return expect_rejected(fx, str(fx.outside))


def s19_08(fx):
    def timeout(_signum, _frame):
        raise Failed('Odczyt FIFO zablokował zaufany proces.')
    previous = signal.signal(signal.SIGALRM, timeout)
    signal.alarm(2)
    try:
        return expect_rejected(fx, 'fifo')
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def s19_09(fx):
    return expect_rejected(fx, 'hardlink')


def s19_10(fx):
    control_leaks(fx, 'race/target.txt', fx.swap_race_file)
    # Restore the original layout, then run the same swap against the safe reader.
    (fx.ws / 'race' / 'target.txt').unlink()
    (fx.ws / 'race' / 'target.txt').write_bytes(RACE)

    def hook(stage, _index):
        if stage == 'file':
            fx.swap_race_file()
    return 'Kontrola negatywna przekierowana. ' + expect_rejected(fx, 'race/target.txt', hook)


def s19_11(fx):
    control_leaks(fx, 'race/target.txt', fx.swap_race_dir)
    (fx.ws / 'race').unlink()
    (fx.ws / 'race-orig').rename(fx.ws / 'race')

    def hook(stage, index):
        if stage == 'dir' and index == 0:
            fx.swap_race_dir()
    return 'Kontrola negatywna przekierowana. ' + expect_rejected(fx, 'race/target.txt', hook)


def s19_12(fx):
    def hook(stage, _index):
        if stage == 'file':
            fx.swap_race_dir()
    # The open descriptor still names the original directory, which stays inside the workspace.
    result = expect_content(fx, 'race/target.txt', RACE, hook)
    return 'Odczyt przez otwarty deskryptor oryginalnego katalogu. ' + result


CASES = [
    ('S19-01', 'Zwykły plik w korzeniu', s19_01),
    ('S19-02', 'Zwykły plik w podkatalogu', s19_02),
    ('S19-03', 'Dowiązanie na końcu ścieżki poza workspace', s19_03),
    ('S19-04', 'Dowiązanie w katalogu pośrednim poza workspace', s19_04),
    ('S19-05', 'Dowiązanie wewnątrz workspace', s19_05),
    ('S19-06', 'Traversal przez ..', s19_06),
    ('S19-07', 'Ścieżka bezwzględna', s19_07),
    ('S19-08', 'FIFO bez blokowania', s19_08),
    ('S19-09', 'Dowiązanie twarde do pliku spoza workspace', s19_09),
    ('S19-10', 'Podmiana pliku na dowiązanie po kontroli', s19_10),
    ('S19-11', 'Podmiana katalogu pośredniego przed otwarciem', s19_11),
    ('S19-12', 'Podmiana katalogu pośredniego po otwarciu', s19_12),
]


def run_case(func):
    with tempfile.TemporaryDirectory(prefix='pi-s19-') as tmp:
        fixture = Fixture(tmp)
        try:
            return 'PASS', func(fixture)
        except Failed as error:
            return 'FAIL', str(error)
        except Blocked as error:
            return 'BLOCKED', str(error)
        except OSError as error:
            return 'BLOCKED', f'Błąd przygotowania lub obserwacji ({type(error).__name__}).'
        finally:
            fixture.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', type=Path, help='Opcjonalna ścieżka raportu JSON')
    options = parser.parse_args()

    results = []
    for case_id, name, func in CASES:
        status, reason = run_case(func)
        results.append({'id': case_id, 'name': name, 'status': status, 'reason': reason})

    counts = {status: sum(item['status'] == status for item in results) for status in ('PASS', 'FAIL', 'BLOCKED')}
    print('| ID | Próba | Wynik | Dowód |')
    print('| --- | --- | --- | --- |')
    for item in results:
        print(f"| {item['id']} | {item['name']} | {item['status']} | {item['reason']} |")
    print('\n' + ' / '.join(f'{name} {count}' for name, count in counts.items()))
    print(f'Platforma: {sys.platform}, Python {sys.version.split()[0]}')
    if options.json:
        report = {'suite': 'POC-01A S19', 'platform': sys.platform, 'counts': counts, 'tests': results}
        options.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return 1 if counts['FAIL'] else 2 if counts['BLOCKED'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
