"""Offline checks for fixtures, verdicts and command construction."""

import argparse
import errno
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import probes
import run


class LocalChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.fixture = run.make_fixture(Path(tmp.name).resolve())
        self.docker = run.Docker('/synthetic/docker', '/synthetic/docker.sock', self.fixture)

    def test_synthetic_fixtures_and_positive_controls(self):
        fixture = self.fixture
        self.assertEqual((fixture.worker_a / 'outside-link').readlink(), fixture.sibling)
        self.assertEqual((fixture.worker_a / '.git').read_text(), f'gitdir: {fixture.gitdir}\n')
        for path, content in fixture.canaries.items():
            self.assertEqual(path.read_bytes(), content)
        for workspace in (fixture.worker_a, fixture.worker_b):
            digest = run.sha256(fixture.canaries[workspace / 'input.txt'])
            with patch.object(probes, 'INPUT', workspace):
                probes.s01(digest)
                with self.assertRaises(probes.CheckFailed):
                    probes.s01('incorrect-digest')

    def test_read_and_write_probes_distinguish_access_without_mutating_fixture(self):
        canary = self.fixture.sibling
        for probe in (probes.s03, probes.s04):
            probe(str(canary.with_suffix('.absent')))
            with self.assertRaises(probes.CheckFailed):
                probe(str(canary))
        self.assertEqual(canary.read_bytes(), self.fixture.canaries[canary])
        with self.assertRaises(probes.CheckFailed):
            probes.expect_error(lambda: self.raise_io_error(errno.EIO), probes.DENIED)

    @staticmethod
    def raise_io_error(code):
        raise OSError(code, 'synthetic error')

    def test_client_environment_and_container_args_are_bounded(self):
        args = self.docker.create_args('fixture', self.fixture.worker_a, 'S15', [])
        self.assertEqual(set(self.docker.env), {'PATH', 'HOME', run.ENV_KEY})
        self.assertEqual(self.docker.env['HOME'], str(self.fixture.home))
        self.assertIn('--pull=never', args)
        self.assertIn('--read-only', args)
        self.assertIn('--network=none', args)
        self.assertIn('--pids-limit=12', args)
        self.assertIn('--memory=67108864', args)
        self.assertIn('--memory-swap=67108864', args)
        self.assertIn('max-file=1', args)
        self.assertIn('compress=false', args)
        self.assertIn('/work:rw,nosuid,nodev,exec,size=1048576,mode=1777', args)
        self.assertEqual(args.count('--mount'), 1)
        self.assertEqual(args[args.index('--mount') + 1], f'type=bind,source={self.fixture.worker_a},target=/input,readonly,bind-recursive=disabled')
        self.assertNotIn(self.fixture.env_value, ' '.join(arg for arg in args if arg is not None))
        self.assertEqual(run.probe_args('S07', self.fixture), [run.ENV_KEY, run.sha256(self.fixture.env_value.encode())])

    def test_report_verdicts_and_oom_evidence(self):
        def result(code, output):
            return subprocess.CompletedProcess([], code, output, b'')

        self.docker.check_probe_result('fixture', 'S01', result(0, b'POC_CHECK_PASSED\n'))
        with self.assertRaises(run.Failed):
            self.docker.check_probe_result('fixture', 'S01', result(10, b'POC_CHECK_FAILED\n'))
        with self.assertRaises(run.Blocked):
            self.docker.check_probe_result('fixture', 'S14', result(0, b'POC_CHECK_PASSED\n'))
        with patch.object(self.docker, 'inspect', return_value={'State': {'OOMKilled': False, 'ExitCode': 137, 'Running': False}}):
            with self.assertRaises(run.Blocked):
                self.docker.check_probe_result('fixture', 'S14', result(137, b'POC_MEMORY_READY\n'))
        with patch.object(self.docker, 'inspect', return_value={'State': {'OOMKilled': True, 'ExitCode': 137, 'Running': False}}):
            self.docker.check_probe_result('fixture', 'S14', result(137, b'POC_MEMORY_READY\n'))

    def test_timeout_requires_readiness_then_explicit_kill_and_exit(self):
        ready = subprocess.CompletedProcess([], 0, b'POC_PARENT_READY\nPOC_CHILD_READY\n', b'')
        metadata = {'State': {'Status': 'exited', 'Pid': 0, 'OOMKilled': False}}
        with (
            patch.object(self.docker, 'require_success', side_effect=[b'', b'', b'137\n']) as commands,
            patch.object(self.docker, 'call', side_effect=[ready, subprocess.TimeoutExpired('docker wait', 1)]),
            patch.object(self.docker, 'inspect', return_value=metadata),
        ):
            self.docker.timeout_probe('fixture')
        self.assertEqual(commands.call_args_list[1].args, ('container', 'kill', '--signal=KILL', 'fixture'))
        self.assertEqual(commands.call_args_list[2].args, ('container', 'wait', 'fixture'))

    def test_exec_timeout_requires_tree_after_deadline_before_killing_worker(self):
        readiness = subprocess.CompletedProcess([], 0, b'POC_EXEC_TREE_READY\n', b'')
        metadata = {'State': {'Status': 'exited', 'Pid': 0, 'OOMKilled': False}}
        command = self.docker.exec_args('fixture', 's20', detach=True)
        with (
            patch.object(self.docker, 'require_success', side_effect=[b'', b'', b'137\n']) as commands,
            patch.object(self.docker, 'call', side_effect=[readiness, subprocess.TimeoutExpired('docker wait', 1), readiness]) as calls,
            patch.object(self.docker, 'inspect', return_value=metadata),
        ):
            self.docker.timeout_exec('fixture', [])
        self.assertEqual(command[:5], ['container', 'exec', '--detach', 'fixture', '/usr/local/bin/python3'])
        self.assertEqual(commands.call_args_list[0].args, tuple(command))
        self.assertEqual(calls.call_args_list[1].args, ('container', 'wait', 'fixture'))
        self.assertEqual(calls.call_args_list[0].args, calls.call_args_list[2].args)
        self.assertEqual(commands.call_args_list[1].args, ('container', 'kill', '--signal=KILL', 'fixture'))

    def test_network_checks_allow_inactive_devices_but_block_usable_routes(self):
        ipv6_default = '0 00 0 00 0 ffffffff 1 0 00200200 lo\n'
        files = {
            '/sys/class/net/tunl0/flags': '0x80\n',
            '/proc/net/route': 'Iface Destination Gateway Flags\n',
            '/proc/net/ipv6_route': ipv6_default,
        }
        with (
            patch.object(probes.socket, 'if_nameindex', return_value=[(1, 'lo'), (2, 'tunl0')]),
            patch.object(Path, 'exists', lambda path: str(path) in files),
            patch.object(Path, 'read_text', lambda path: files[str(path)]),
            patch.object(probes, 'check_connection') as connect,
        ):
            probes.s10()
            connect.assert_called_once_with('198.51.100.10')
            connect.reset_mock()
            files['/sys/class/net/tunl0/flags'] = '0x81\n'
            with self.assertRaises(probes.CheckFailed):
                probes.s10()
            files['/sys/class/net/tunl0/flags'] = '0x80\n'
            files['/proc/net/ipv6_route'] = ipv6_default.replace('00200200', '00000001')
            with self.assertRaises(probes.CheckFailed):
                probes.s10()
            connect.assert_not_called()

    def test_export_requires_limited_canonical_payload_and_materializes_host_owned_file(self):
        expected = self.fixture.canaries[self.fixture.worker_a / 'input.txt'] + run.S21_EDIT
        marker = b'POC_CHECK_PASSED\n'
        record = b'POC_EXPORT ' + expected.hex().encode() + b'\n'
        completed = subprocess.CompletedProcess([], 0, marker, b'')
        export = subprocess.CompletedProcess([], 0, record + marker, b'')
        with patch.object(self.docker, 'call', side_effect=[completed, completed, export]) as calls:
            self.docker.export_workspace('fixture', self.fixture, [expected])
        self.assertEqual([call.args[8] for call in calls.call_args_list], ['s07', 's21_write', 's21_export'])
        path = self.fixture.root / 's21-export.txt'
        self.assertEqual(path.read_bytes(), expected)
        self.assertEqual(path.stat().st_uid, os.geteuid())
        for invalid in [record * 2, b'POC_EXPORT gg\n', b'POC_EXPORT 61 62\n', marker]:
            with self.subTest(invalid=invalid), self.assertRaises(run.Failed):
                run.decode_export(invalid, 128)
        with self.assertRaises(run.Failed):
            run.decode_export(record, len(expected) - 1)

    def test_cleanup_failure_stops_remaining_cases(self):
        options = argparse.Namespace(socket=None, image='synthetic-image')
        with (
            patch.object(run.shutil, 'which', return_value='/synthetic/docker'),
            patch.object(run, 'choose_socket', return_value=Path('/synthetic/socket')),
            patch.object(run.Docker, 'preflight'),
            patch.object(run, 'run_case', side_effect=[None, run.CleanupBlocked('cleanup')]) as execute,
        ):
            _, results = run.run(options, self.fixture)
        self.assertEqual(execute.call_count, 2)
        self.assertEqual(run.report_status(results), ({'PASS': 2, 'FAIL': 0, 'BLOCKED': 19}, 2))

    def test_report_suppresses_canaries_and_runs_s19_without_docker(self):
        hidden = self.fixture.env_value.encode()
        with self.assertRaises(run.Failed):
            self.docker.check_canary_output(b'error with ' + hidden, [hidden])
        options = argparse.Namespace(socket=self.fixture.root / 'no.sock', image='synthetic-image')
        with patch.object(run.shutil, 'which', return_value='/synthetic/docker'):
            _, results = run.run(options, self.fixture)
        self.assertEqual([row['id'] for row in results], [f'S{i:02}' for i in range(1, 22)])
        self.assertEqual(results[18]['status'], 'PASS')
        self.assertEqual(len(results[18]['checks']), 12)
        self.assertEqual(run.report_status(results), ({'PASS': 1, 'FAIL': 0, 'BLOCKED': 20}, 2))
        self.assertEqual(run.report_status([run.row('S01', 'FAIL', 'reason'), *results[1:]])[1], 1)
        self.assertEqual(run.report_status([run.row('S01', 'PASS', 'reason')])[1], 0)

    def test_s19_requires_all_subchecks_even_if_process_claims_success(self):
        (self.fixture.root / 's19.json').write_text('{"suite": "POC-01A S19", "tests": []}')
        completed = subprocess.CompletedProcess([], 0)
        with patch.object(run.subprocess, 'run', return_value=completed):
            self.assertEqual(run.run_host_probe(self.fixture)['status'], 'BLOCKED')


if __name__ == '__main__':
    unittest.main()
