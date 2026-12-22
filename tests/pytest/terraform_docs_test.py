"""Test how `terraform_docs` reads `output` from `.terraform-docs.yml`.

The hook takes `output.file` and `output.mode` from the config with `grep`
and passes them to `terraform-docs` as CLI flags. A value that it reads
wrongly names a file that does not exist, and the hook skips a directory
without that file and exits with 0, so the docs silently stay outdated.

The test drives the real hook script as a subprocess with a stub
`terraform-docs` that records its argv.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
HOOK_PATH = REPO_ROOT / 'hooks' / 'terraform_docs.sh'

# WPS226 keeps repeated literals out of the module.
ENCODING = 'utf-8'

BASH = shutil.which('bash') or 'bash'

MARKERS = '<!-- BEGIN_TF_DOCS -->\n<!-- END_TF_DOCS -->\n'

EXECUTABLE_MODE = 0o755

HOOK_TIMEOUT_SECONDS = 300

pytestmark = pytest.mark.skipif(
    sys.platform == 'win32',
    reason=(
        'Hook-subprocess tests are skipped on Windows: this repository '
        'does not fully support/guarantee Windows hook execution '
        '(see README.md / .github/CONTRIBUTING.md).'
    ),
)


@pytest.mark.parametrize(
    ('output_config', 'hook_args', 'expected_flags'),
    (
        pytest.param(
            'file: DOCS.md\n  mode: replace',
            (),
            '--output-mode=replace --output-file=DOCS.md',
            id='values-from-config',
        ),
        pytest.param(
            'file: ""\n  mode: inject',
            (),
            '--output-mode=inject --output-file=README.md',
            id='empty-file-uses-default',
        ),
        pytest.param(
            'file: ""\n  mode: inject',
            ('--hook-config=--path-to-file=DOCS.md',),
            '--output-mode=inject --output-file=DOCS.md',
            id='empty-file-uses-path-to-file',
        ),
        pytest.param(
            'file: DOCS.md # per module\n  mode: replace # whole file',
            (),
            '--output-mode=replace --output-file=DOCS.md',
            id='trailing-comments',
        ),
    ),
)
def test_output_settings_from_config(  # pragma: win32 no cover
    tmp_path: Path,
    output_config: str,
    hook_args: tuple[str, ...],
    expected_flags: str,
) -> None:
    """Check which output flags `terraform-docs` gets for a config.

    Args:
        tmp_path: Pytest-provided temporary directory.
        output_config: Body of the `output` section of the config.
        hook_args: Extra arguments to pass to the hook.
        expected_flags: Output flags the stub must record.
    """
    calls_log_path = tmp_path / 'invocations.log'
    # Created up front, as the hook may never run the stub.
    calls_log_path.write_text('', encoding=ENCODING)
    stub_path = tmp_path / 'bin' / 'terraform-docs'
    stub_path.parent.mkdir()
    stub_path.write_text(
        f'#!/usr/bin/env bash\necho "$*" >> "{calls_log_path}"\n',
        encoding=ENCODING,
    )
    stub_path.chmod(EXECUTABLE_MODE)

    work_dir = tmp_path / 'repo'
    work_dir.mkdir()
    (work_dir / '.terraform-docs.yml').write_text(
        f'formatter: markdown table\noutput:\n  {output_config}\n',
        encoding=ENCODING,
    )
    for docs_file_name in ('README.md', 'DOCS.md'):
        (work_dir / docs_file_name).write_text(MARKERS, encoding=ENCODING)

    hook_run = subprocess.run(  # noqa: S603
        (
            BASH,
            str(HOOK_PATH),
            '--args=--config=.terraform-docs.yml',
            *hook_args,
            '--',
            'main.tf',
        ),
        cwd=work_dir,
        env={
            'PATH': f'{stub_path.parent}{os.pathsep}{os.environ["PATH"]}',
            'HOME': os.environ.get('HOME', ''),
            'LC_ALL': 'C',
            'PRE_COMMIT_COLOR': 'never',
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
        timeout=HOOK_TIMEOUT_SECONDS,
    )

    assert hook_run.returncode == 0, hook_run.stdout
    assert calls_log_path.read_text(encoding=ENCODING).startswith(
        f'{expected_flags} ',
    ), hook_run.stdout
