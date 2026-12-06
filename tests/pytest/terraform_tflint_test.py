"""Test for the opt-in `terraform get` stage in `terraform_tflint`.

`terraform_tflint` can only inspect modules that already exist under
`.terraform/modules`, so a rule that follows a remote module fails with
`module is not found. Did you run "terraform init"?`. The hook gained an
opt-in `--hook-config=--tf-get=true` that runs `terraform get` in every
directory before `tflint` starts, the same way `terraform_validate`
reuses `common::terraform_init`.

The test drives the real hook script as a subprocess with stub `tflint`
and `terraform` binaries that record their argv, so it observes the only
thing that separates the two modes: whether Terraform ran at all.
Without the flag the recording must stay empty; with it, exactly one
`get` invocation must be recorded.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
HOOKS_DIR = REPO_ROOT / 'hooks'
HOOK_NAME = 'terraform_tflint.sh'

# The manifest triggers this hook on `(\.tf)$` files only.
TF_FILE_NAME = 'main.tf'
TF_FILE = 'resource "null_resource" "a" {}\n'

# WPS226 keeps repeated literals out of the module.
ENCODING = 'utf-8'

BASH = shutil.which('bash') or 'bash'

TF_GET_ARG = '--hook-config=--tf-get=true'
# `common::terraform_get` appends `-no-color` because the hook is run with
# `PRE_COMMIT_COLOR=never` below, exactly as `terraform_validate` does.
TF_GET_CALL = 'get -no-color\n'
NO_CALL = ''

HOOK_TIMEOUT_SECONDS = 300

pytestmark = pytest.mark.skipif(
    sys.platform == 'win32',
    reason=(
        'Hook-subprocess tests are skipped on Windows: this repository '
        'does not fully support/guarantee Windows hook execution '
        '(see README.md / .github/CONTRIBUTING.md).'
    ),
)


def _write_recording_stub(  # pragma: win32 no cover
    path: Path,
    log_path: Path,
) -> None:
    """Write a fake binary that records its argv and exits 0.

    Args:
        path: Location to create the executable stub at.
        log_path: File the stub appends each invocation's arguments to.
    """
    script = (
        '#!/usr/bin/env bash\n'
        f'printf "%s\\n" "$*" >> "{log_path}"\n'
        'exit 0\n'
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(script, encoding=ENCODING)
    exec_bits = stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH
    path.chmod(path.stat().st_mode | exec_bits)


@pytest.fixture
def tf_dir(tmp_path: Path) -> Path:  # pragma: win32 no cover
    """Create a directory holding a Terraform file to lint.

    Args:
        tmp_path: Pytest-provided temporary directory.

    Returns:
        Path to the created directory.
    """
    work_dir = tmp_path / 'repo'
    work_dir.mkdir()
    (work_dir / TF_FILE_NAME).write_text(TF_FILE, encoding=ENCODING)
    return work_dir


def _run_hook(  # pragma: win32 no cover
    hook_config_args: tuple[str, ...],
    *,
    cwd: Path,
    bin_dir: Path,
) -> subprocess.CompletedProcess[str]:
    """Invoke the hook on the Terraform file with the given arguments.

    Args:
        hook_config_args: `--hook-config` values to pass to the hook.
        cwd: Directory to run the hook from.
        bin_dir: Directory holding the stubs, prepended to `PATH`.

    Returns:
        The completed process, with stderr folded into `.stdout`.
    """
    hook_path = HOOKS_DIR / HOOK_NAME
    if not hook_path.is_file():  # pragma: no cover
        # `hooks/` ships only in the sdist, so a packaging regression must
        # fail with a pointed message rather than a confusing mismatch.
        pytest.fail(f'Hook script not found: {hook_path}')
    env = {
        'PATH': f'{bin_dir}{os.pathsep}{os.environ["PATH"]}',
        'HOME': os.environ.get('HOME', ''),
        'LC_ALL': 'C',
        # Keeps `common::colorify` output plain, so the transcript assertions
        # below are not defeated by ANSI escapes.
        'PRE_COMMIT_COLOR': 'never',
    }
    return subprocess.run(  # noqa: S603
        (
            BASH,
            str(hook_path),
            *hook_config_args,
            '--',
            TF_FILE_NAME,
        ),
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
        timeout=HOOK_TIMEOUT_SECONDS,
    )


@pytest.mark.parametrize(
    ('hook_config_args', 'expected_calls'),
    (
        pytest.param((), NO_CALL, id='tf-get-disabled'),
        pytest.param((TF_GET_ARG,), TF_GET_CALL, id='tf-get-enabled'),
    ),
)
def test_tf_get_runs_only_when_requested(  # pragma: win32 no cover
    tf_dir: Path,
    tmp_path: Path,
    hook_config_args: tuple[str, ...],
    expected_calls: str,
) -> None:
    """Check Terraform is invoked only when `--tf-get=true` is set.

    Args:
        tf_dir: Directory with the Terraform file the hook lints.
        tmp_path: Pytest-provided temporary directory.
        hook_config_args: `--hook-config` values for this case.
        expected_calls: Exact stub Terraform transcript this case allows.
    """
    bin_dir = tmp_path / 'bin'
    tf_log_path = tmp_path / 'terraform-invocations.log'
    # Created up front so the assertion below reads it unconditionally: an
    # `exists()` guard would leave one branch unexecuted under the suite's
    # 100%-branch-coverage requirement.
    tf_log_path.write_text('', encoding=ENCODING)
    _write_recording_stub(bin_dir / 'terraform', tf_log_path)
    _write_recording_stub(bin_dir / 'tflint', tmp_path / 'tflint.log')

    hook_run = _run_hook(hook_config_args, cwd=tf_dir, bin_dir=bin_dir)

    tf_calls = tf_log_path.read_text(encoding=ENCODING)
    assert tf_calls == expected_calls, hook_run.stdout
    assert hook_run.returncode == 0, hook_run.stdout
