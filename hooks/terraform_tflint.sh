#!/usr/bin/env bash

set -eo pipefail

# globals variables
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
readonly SCRIPT_DIR
# shellcheck source=_common.sh
. "$SCRIPT_DIR/_common.sh"

function main {
  common::initialize "$SCRIPT_DIR"
  common::parse_cmdline "$@"
  common::export_provided_env_vars "${ENV_VARS[@]}"
  common::parse_and_export_env_vars
  common::scrub_git_env

  # JFYI: tflint color already suppressed via PRE_COMMIT_COLOR=never

  local -r tool_name="tflint"
  local -r tool_version=$(common::get_hook_config_value "--tool-version")
  local tool_path
  tool_path=$(common::resolve_tool_path "$tool_name" "$tool_version") || exit $?
  readonly tool_path

  # Download Terraform modules before linting so that `tflint` can follow
  # them. Opt-in, because it costs an extra Terraform process start per
  # directory, even when every module is already downloaded.
  TF_GET="false"
  if [[ "$(common::get_hook_config_value "--run-tf-get")" == "true" ]]; then
    TF_GET="true"
    TF_PATH=$(common::get_tf_binary_path "$(common::get_hook_config_value "--tf-version")") || exit $?
    readonly TF_PATH
  elif [[ "${HOOK_CONFIG[*]}" == *"--run-tf-get"* ]]; then
    # Bare flag, a value other than `true`, or `--run-tf-get=true` grouped with other settings
    common::colorify "yellow" "WARNING: '--run-tf-get' is ignored." \
      "It must be passed as '--hook-config=--run-tf-get=true'," \
      "one setting per '--hook-config' argument."
  fi
  readonly TF_GET

  # Run `tflint --init` for check that plugins installed.
  # It should run once on whole repo.
  {
    # shellcheck disable=SC2153 # ARGS is set in common::parse_cmdline
    TFLINT_INIT=$("$tool_path" --init "${ARGS[@]}" 2>&1) 2> /dev/null &&
      common::colorify "green" "Command 'tflint --init' successfully done:" &&
      echo -e "${TFLINT_INIT}\n\n\n"
  } || {
    local exit_code=$?
    common::colorify "red" "Command 'tflint --init' failed:"
    echo -e "${TFLINT_INIT}"
    return ${exit_code}
  }

  common::per_dir_hook "$HOOK_ID" "$tool_path" "${#ARGS[@]}" "${ARGS[@]}" "${FILES[@]}"
}

#######################################################################
# Unique part of `common::per_dir_hook`. The function is executed in loop
# on each provided dir path. Run wrapped tool with specified arguments
# Arguments:
#   dir_path (string) PATH to dir relative to git repo root.
#     Can be used in error logging
#   change_dir_in_unique_part (string/false) Modifier which creates
#     possibilities to use non-common chdir strategies.
#     Availability depends on hook.
#   parallelism_disabled (bool) if true - skip lock mechanism
#   args (array) arguments that configure wrapped tool behavior
#   tool_path (string) resolved path to the wrapped tool's binary
# Outputs:
#   If failed - print out hook checks status
#######################################################################
function per_dir_hook_unique_part {
  local -r dir_path="$1"
  local -r change_dir_in_unique_part="$2"
  # shellcheck disable=SC2034 # Unused var.
  local -r parallelism_disabled="$3"
  local -r tool_path="$4"
  shift 4
  local -a -r args=("$@")

  local chdir_in_args="false"

  if [ "$change_dir_in_unique_part" == "delegate_chdir" ]; then
    local dir_args="--chdir=$dir_path"
    chdir_in_args="true"
  fi

  # `tflint` can only inspect modules that are already on disk
  if [[ "$TF_GET" == "true" ]]; then
    common::terraform_get "$tool_path" "$dir_path" "$TF_PATH" "$chdir_in_args" || return $?
  fi

  # shellcheck disable=SC2086 # we need to remove the arg if its unset
  TFLINT_OUTPUT=$("$tool_path" ${dir_args:-} "${args[@]}" 2>&1)
  local exit_code=$?

  if [ $exit_code -ne 0 ]; then
    common::colorify "yellow" "TFLint in $dir_path/:"
    echo -e "$TFLINT_OUTPUT"
  fi

  # return exit code to common::per_dir_hook
  return $exit_code
}

[ "${BASH_SOURCE[0]}" != "$0" ] || main "$@"
