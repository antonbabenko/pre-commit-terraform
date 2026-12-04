"""Opt-in acceptance tests with provisioned, released runtimes.

Run this file directly, not as part of the deterministic unit suite. Required
operator environment variables: IACGV_TEST_PRODUCT, IACGV_TEST_SCANNER,
IACGV_TEST_HOOK_REPO (a committed checkout), IACGV_TEST_PRE_COMMIT and
IACGV_TEST_DIRECTORY (new evidence directory). No dependencies are installed
by this test. pre-commit provisions its ordinary adapter environment.
"""

# Standalone unittest runner; deliberately outside the pytest unit namespace.
# ruff: noqa: INP001

from __future__ import annotations

import json
import os
import subprocess
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Final, TypeAlias, cast


if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager

    Subtest: TypeAlias = Callable[
        [unittest.TestCase, str],
        AbstractContextManager[None],
    ]


BAD = (
    'resource "aws_ebs_volume" "target" {\n'
    '  availability_zone = "us-east-1a"\n'
    '  size = 1\n'
    '  encrypted = false\n}\n'
)
TARGET = 'CKV_AWS_3=aws_ebs_volume.target'
TIMEOUT = 900
GIT = 'git'
AFTER = 'after'
HOOK_ID = 'terraform_iac_guard_v'
CONFIG_FILE = '.pre-commit-config.yaml'
RUN_COMMAND = 'run'
RUN_PATTERN = 'run-*'
JSON_LOADS: Final[Callable[[str], object]] = json.loads
JSON_DUMPS: Final[Callable[[object], str]] = json.dumps
SUBTEST: Final[Subtest] = unittest.TestCase.subTest


PrecommitConfiguration: TypeAlias = tuple[
    dict[str, object],
    list[str],
    dict[str, object],
]


class ReleasedProductTests(unittest.TestCase):
    """Real scanner verdicts and real pre-commit process exits."""

    def setUp(self) -> None:
        """Create a fresh consumer per test and preserve all evidence."""
        self.product = os.environ['IACGV_TEST_PRODUCT']
        self.scanner = os.environ['IACGV_TEST_SCANNER']
        self.precommit = os.environ['IACGV_TEST_PRE_COMMIT']
        self.source = Path(os.environ['IACGV_TEST_HOOK_REPO'])
        self.directory = Path(os.environ['IACGV_TEST_DIRECTORY']) / self.id()
        self.directory.mkdir(parents=True, exist_ok=False)
        self.root = self.directory / 'consumer with spaces; $literal [test]'
        self.root.mkdir()
        # CWD content must not shadow the isolated adapter/product imports.
        (self.root / 'json.py').write_text(
            'raise RuntimeError("cwd import")\n',
        )
        self._environment = dict(
            os.environ,
            PYTHONDONTWRITEBYTECODE='1',
            PRE_COMMIT_HOME=str(self.directory.parent / 'precommit-cache'),
        )
        self._sequence = 0
        self.command([GIT, 'init', '-q'])
        for name, source in (
            ('before', BAD),
            (AFTER, BAD.replace('false', 'true')),
            ('unchanged', f'{BAD}# changed snapshot; same defect\n'),
            ('deleted', 'locals { harmless = true }\n'),
            ('duplicate', BAD + BAD),
            ('malformed', 'resource { !!!'),
            (
                'wrong-resource',
                BAD
                + BAD.replace('"target"', '"other"').replace('false', 'true'),
            ),
            (
                'suppressed',
                BAD.replace(
                    '  size',
                    '  # checkov:skip=CKV_AWS_3:negative control\n  size',
                ),
            ),
        ):
            path = self.root / name
            path.mkdir()
            (path / 'main.tf').write_text(source)
        (self.root / 'after/second.tf').write_text(
            'locals { multiple = true }\n',
        )

    def command(
        self,
        arguments: list[str],
        cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Retain literal test argv output and process status.

        Returns:
            CompletedProcess: Observed process result.
        """
        self._sequence += 1
        completed = subprocess.run(  # noqa: S603 — explicit test commands, no shell
            arguments,
            cwd=cwd or self.root,
            env=self._environment,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
            timeout=TIMEOUT,
        )
        (self.directory / f'{self._sequence}.log').write_text(completed.stdout)
        return completed

    def test_repair_verdicts(self) -> None:  # noqa: WPS210 — explicit evidence per case
        """Require real fail/pass evidence and reject negative controls."""
        for after, target, expected in (
            (AFTER, TARGET, 0),
            ('unchanged', TARGET, 1),
            ('wrong-resource', TARGET, None),
            ('deleted', TARGET, None),
            ('duplicate', TARGET, None),
            ('malformed', TARGET, None),
            ('suppressed', TARGET, None),
            (AFTER, 'CKV_AWS_3=aws_ebs_volume.absent', None),
            (AFTER, 'CKV_AWS_19=aws_ebs_volume.target', None),
        ):
            with SUBTEST(self, f'{after=} {target=}'):
                report = self.directory / f'report-{self._sequence}.json'
                completed = self.command(
                    [
                        self.product,
                        '-IBm',
                        'iac_guard_v.cli',
                        'verify',
                        '--before',
                        str(self.root / 'before'),
                        '--after',
                        str(self.root / after),
                        '--framework',
                        'terraform',
                        '--local-trusted',
                        '--checkov-executable',
                        self.scanner,
                        '--target',
                        target,
                        '--format',
                        'json',
                        '--output',
                        str(report),
                        '--quiet',
                    ],
                )
                payload = cast(
                    'dict[str, object]',
                    JSON_LOADS(
                        report.read_text()
                        if report.exists()
                        else completed.stdout,
                    ),
                )
                assert completed.returncode == payload['exit_code']
                if expected is None:
                    assert completed.returncode != 0
                    assert payload.get('verdict') != 'VERIFIED'
                else:
                    assert completed.returncode == expected
                    assert (
                        payload['verdict']
                        == {
                            0: 'VERIFIED',
                            1: 'FAILED',
                            3: 'INCONCLUSIVE',
                        }[expected]
                    )

    def test_precommit(self) -> None:  # noqa: WPS210 — retain request, reports and process evidence
        """Exercise manifest metadata and different pre-commit selections."""
        self.configure_precommit()
        for files in (
            [CONFIG_FILE],
            ['after/main.tf', 'after/second.tf'],
            [],
        ):
            with SUBTEST(self, f'{files=}'):
                reports = self.root / '.git/iac-guard-v/runs'
                before = set(reports.glob(RUN_PATTERN))
                completed = self.command(
                    [
                        self.precommit,
                        RUN_COMMAND,
                        HOOK_ID,
                        '--verbose',
                        '--files',
                        *files,
                    ],
                    cwd=self.root / AFTER,
                )
                assert completed.returncode == 0, completed.stdout
                fresh = set(reports.glob(RUN_PATTERN)) - before
                assert len(fresh) == 1

    def test_precommit_failure(self) -> None:
        """A real FAILED/1 verifier must fail the outer pre-commit process."""
        config, arguments, _hook = self.configure_precommit()
        arguments[arguments.index('--after=after')] = '--after=unchanged'
        (self.root / CONFIG_FILE).write_text(JSON_DUMPS(config))
        self.command([GIT, 'add', '.'])
        failed = self.command(
            [self.precommit, RUN_COMMAND, HOOK_ID, '--all-files'],
        )
        assert failed.returncode == 1, failed.stdout

    def test_manual_stage(self) -> None:  # noqa: WPS210 — explicit stage, request and report evidence
        """Test deliberate commit-stage omission and manual verification."""
        config, _arguments, hook_definition = self.configure_precommit()
        hook_definition['stages'] = ['manual']
        (self.root / CONFIG_FILE).write_text(JSON_DUMPS(config))
        self.command([GIT, 'add', '.'])
        reports = self.root / '.git/iac-guard-v/runs'
        existing = set(reports.glob(RUN_PATTERN))
        omitted = self.command(
            [
                self.precommit,
                RUN_COMMAND,
                '--all-files',
            ],
        )
        assert omitted.returncode == 0, omitted.stdout
        assert set(reports.glob(RUN_PATTERN)) == existing
        manual = self.command(
            [
                self.precommit,
                RUN_COMMAND,
                HOOK_ID,
                '--hook-stage',
                'manual',
                '--verbose',
            ],
        )
        assert manual.returncode == 0, manual.stdout
        fresh = set(reports.glob(RUN_PATTERN)) - existing
        assert len(fresh) == 1
        hook_definition.pop('stages')

    def configure_precommit(
        self,
    ) -> PrecommitConfiguration:
        """Write the tested hook configuration and return its trusted fields.

        Returns:
            tuple: Configuration, product arguments and hook definition.
        """
        revision = self.command(
            [GIT, '-C', str(self.source), 'rev-parse', 'HEAD'],
        ).stdout.strip()
        arguments = [
            f'--iacgv-python={self.product}',
            '--local-trusted',
            '--before=before',
            '--after=after',
            '--framework=terraform',
            f'--target={TARGET}',
            f'--checkov-executable={self.scanner}',
        ]
        hook_definition: dict[str, object] = {
            'id': HOOK_ID,
            'args': arguments,
        }
        config: dict[str, object] = {
            'repos': [
                {
                    'repo': str(self.source),
                    'rev': revision,
                    'hooks': [hook_definition],
                },
            ],
        }
        (self.root / CONFIG_FILE).write_text(JSON_DUMPS(config))
        self.command([GIT, 'add', '.'])
        return config, arguments, hook_definition


if __name__ == '__main__':
    unittest.main()
