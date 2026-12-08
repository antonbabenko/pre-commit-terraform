"""Test for the opt-in `terraform get` stage in `terraform_tflint`.

`terraform_tflint` can only inspect modules that already exist under
`.terraform/modules`, so a rule that follows a remote module fails with
`module is not found. Did you run "terraform init"?`. The hook gained an
opt-in `--hook-config=--run-tf-get=true` that runs `terraform get` in every
directory before `tflint` starts, the same way `terraform_validate`
reuses `common::terraform_init`.

The test drives the real hook script as a subprocess with stub `tflint`
and `terraform` binaries that append their name and argv to one shared
log, so it observes what the hook did and in which order: whether
Terraform ran at all, with which arguments, and whether `tflint` ran
after it.
"""

from __future__ import annotations

import os
import platform
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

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

TF_GET_ARG = '--hook-config=--run-tf-get=true'
# `common::terraform_get` appends `-no-color` because the hook is run with
# `PRE_COMMIT_COLOR=never` below, exactly as `terraform_validate` does.
TFLINT_INIT_CALL = 'tflint --init\n'
TFLINT_CALL = 'tflint\n'
TF_GET_CALL = 'terraform get -no-color\n'

# Placeholder replaced with the directory holding the stub binaries.
BIN_DIR_PLACEHOLDER = '{bin_dir}'

TF_VERSION = '1.9.0'
TERRAFORM = 'terraform'

IGNORED_WARNING = "'--run-tf-get' is ignored"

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
    exit_code: int = 0,
) -> None:
    """Write a fake binary that records its argv and exits.

    Args:
        path: Location to create the executable stub at.
        log_path: File the stub appends each invocation to, as
            `<binary name> <arguments>`.
        exit_code: Exit code the stub finishes with.
    """
    script_lines = (
        '#!/usr/bin/env bash',
        'args="$*"',
        rf'printf "%s\n" "${{0##*/}}${{args:+ $args}}" >> "{log_path}"',
        f'exit {exit_code}',
        '',
    )
    script = '\n'.join(script_lines)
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
    cache_dir: Path,
) -> subprocess.CompletedProcess[str]:
    """Invoke the hook on the Terraform file with the given arguments.

    Args:
        hook_config_args: `--hook-config` values to pass to the hook.
        cwd: Directory to run the hook from.
        bin_dir: Directory holding the stubs, prepended to `PATH`.
        cache_dir: Tool cache root the hook is pointed at.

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
        'PCT_TOOL_CACHE_DIR': str(cache_dir),
        # Keeps `common::colorify` output plain, so the transcript assertions
        # below are not defeated by ANSI escapes.
        'PRE_COMMIT_COLOR': 'never',
    }
    return subprocess.run(  # noqa: S603
        (
            BASH,
            str(hook_path),
            *(
                arg.replace(BIN_DIR_PLACEHOLDER, str(bin_dir))
                for arg in hook_config_args
            ),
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


class HookCase(NamedTuple):
    """One hook invocation and what the stubs must observe.

    Attributes:
        hook_config_args: `--hook-config` values to pass to the hook.
        expected_calls: Exact stub transcript this case allows.
        terraform_exit_code: Exit code of the stub Terraform binaries.
        expect_success: Whether the hook is expected to exit with 0.
        expect_warning: Whether the hook is expected to warn that
            `--run-tf-get` was ignored.
    """

    hook_config_args: tuple[str, ...]
    expected_calls: str
    terraform_exit_code: int = 0
    expect_success: bool = True
    expect_warning: bool = False


@pytest.mark.parametrize(
    'case',
    (
        pytest.param(
            HookCase((), TFLINT_INIT_CALL + TFLINT_CALL),
            id='tf-get-disabled',
        ),
        pytest.param(
            HookCase(
                (TF_GET_ARG,),
                TFLINT_INIT_CALL + TF_GET_CALL + TFLINT_CALL,
            ),
            id='tf-get-enabled',
        ),
        pytest.param(
            HookCase(
                (TF_GET_ARG, '--hook-config=--delegate-chdir'),
                (
                    TFLINT_INIT_CALL
                    + 'terraform -chdir=. get -no-color\n'
                    + 'tflint --chdir=.\n'
                ),
            ),
            id='tf-get-with-delegate-chdir',
        ),
        pytest.param(
            HookCase(
                (TF_GET_ARG,),
                TFLINT_INIT_CALL + TF_GET_CALL,
                terraform_exit_code=1,
                expect_success=False,
            ),
            id='tf-get-failure-skips-tflint',
        ),
        pytest.param(
            HookCase(
                (
                    TF_GET_ARG,
                    f'--hook-config=--tf-path={BIN_DIR_PLACEHOLDER}/tofu',
                ),
                f'{TFLINT_INIT_CALL}tofu get -no-color\n{TFLINT_CALL}',
            ),
            id='tf-get-uses-tf-path',
        ),
        pytest.param(
            HookCase(
                ('--hook-config=--run-tf-get',),
                TFLINT_INIT_CALL + TFLINT_CALL,
                expect_warning=True,
            ),
            id='tf-get-bare-flag-warns',
        ),
        pytest.param(
            HookCase(
                ('--hook-config=--run-tf-get=True',),
                TFLINT_INIT_CALL + TFLINT_CALL,
                expect_warning=True,
            ),
            id='tf-get-other-value-warns',
        ),
        pytest.param(
            HookCase(
                ('--hook-config=--run-tf-get=true; --parallelism-limit=1',),
                TFLINT_INIT_CALL + TFLINT_CALL,
                expect_warning=True,
            ),
            id='tf-get-grouped-with-other-setting-warns',
        ),
    ),
)
def test_tf_get_runs_only_when_requested(  # pragma: win32 no cover
    tf_dir: Path,
    tmp_path: Path,
    case: HookCase,
) -> None:
    """Check Terraform is invoked only when `--run-tf-get=true` is set.

    Args:
        tf_dir: Directory with the Terraform file the hook lints.
        tmp_path: Pytest-provided temporary directory.
        case: Hook arguments and the outcome expected for them.
    """
    bin_dir = tmp_path / 'bin'
    calls_log_path = tmp_path / 'invocations.log'
    # Created up front so the assertion below reads it unconditionally: an
    # `exists()` guard would leave one branch unexecuted under the suite's
    # 100%-branch-coverage requirement.
    calls_log_path.write_text('', encoding=ENCODING)
    for terraform_binary in (TERRAFORM, 'tofu'):
        _write_recording_stub(
            bin_dir / terraform_binary,
            calls_log_path,
            case.terraform_exit_code,
        )
    _write_recording_stub(bin_dir / 'tflint', calls_log_path)

    hook_run = _run_hook(
        case.hook_config_args,
        cwd=tf_dir,
        bin_dir=bin_dir,
        cache_dir=tmp_path / 'cache',
    )

    calls = calls_log_path.read_text(encoding=ENCODING)
    assert calls == case.expected_calls, hook_run.stdout
    assert (hook_run.returncode == 0) is case.expect_success, hook_run.stdout
    assert (IGNORED_WARNING in hook_run.stdout) is case.expect_warning, (
        hook_run.stdout
    )


def _os_arch() -> str:  # pragma: win32 no cover
    """Build the `<os>_<arch>` cache-path segment for this host.

    Mirrors `common::detect_os_arch` (hooks/_common.sh).

    Returns:
        `<os>_<arch>`, e.g. `linux_amd64` or `darwin_arm64`.
    """
    machine = platform.machine()
    arch = {'x86_64': 'amd64', 'aarch64': 'arm64'}.get(machine, machine)
    os_name = platform.system().lower()
    return f'{os_name}_{arch}'


@pytest.mark.parametrize(
    ('tf_path_args', 'cache_tool', 'cache_binary'),
    (
        pytest.param((), TERRAFORM, TERRAFORM, id=TERRAFORM),
        pytest.param(
            ('--hook-config=--tf-path=opentofu',),
            'opentofu',
            'tofu',
            id='opentofu',
        ),
    ),
)
def test_tf_version_uses_cached_binary(  # pragma: win32 no cover
    tf_dir: Path,
    tmp_path: Path,
    tf_path_args: tuple[str, ...],
    cache_tool: str,
    cache_binary: str,
) -> None:
    """Check `--tf-version` resolves Terraform/OpenTofu from the tool cache.

    Args:
        tf_dir: Directory with the Terraform file the hook lints.
        tmp_path: Pytest-provided temporary directory.
        tf_path_args: `--tf-path` hook-config choosing Terraform or OpenTofu.
        cache_tool: Cache directory name of the pinned tool.
        cache_binary: Binary name inside the cache entry.
    """
    bin_dir = tmp_path / 'bin'
    cache_dir = tmp_path / 'cache'
    calls_log_path = tmp_path / 'invocations.log'
    calls_log_path.write_text('', encoding=ENCODING)
    _write_recording_stub(bin_dir / 'tflint', calls_log_path)
    _write_recording_stub(
        cache_dir / cache_tool / TF_VERSION / _os_arch() / cache_binary,
        calls_log_path,
    )

    hook_run = _run_hook(
        (
            TF_GET_ARG,
            f'--hook-config=--tf-version={TF_VERSION}',
            *tf_path_args,
        ),
        cwd=tf_dir,
        bin_dir=bin_dir,
        cache_dir=cache_dir,
    )

    calls = calls_log_path.read_text(encoding=ENCODING)
    assert calls == (
        f'{TFLINT_INIT_CALL}{cache_binary} get -no-color\n{TFLINT_CALL}'
    ), hook_run.stdout
    assert hook_run.returncode == 0, hook_run.stdout
