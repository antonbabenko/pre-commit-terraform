# Access Terraform modules over SSH from Docker

The pre-commit-terraform image includes `openssh-client`, so no additional
system package is needed inside the container. The remaining requirement is to
make your SSH agent or key and `known_hosts` available to the user specified by
`USERID`.

The examples below use the same repository mount and user mapping as the
[recommended Docker command](../README.md#file-permissions).

## Use a running SSH agent

Forward an agent socket that the container user can read:

```bash
TAG=latest
docker run --rm \
  -e "USERID=$(id -u):$(id -g)" \
  -e SSH_AUTH_SOCK=/tmp/pct-ssh-agent.sock \
  -v "$SSH_AUTH_SOCK:/tmp/pct-ssh-agent.sock" \
  -v "$PWD:/lint" -w /lint \
  ghcr.io/antonbabenko/pre-commit-terraform:$TAG run -a
```

Docker Desktop may provide SSH forwarding through a platform-specific socket
path instead of the host's `SSH_AUTH_SOCK`; use the path documented for your
Docker installation.

## Use a private key and known_hosts

If an agent is unavailable, mount a dedicated directory containing the private
key and a `known_hosts` file. Mount it under `/tmp`, not `/root`: with a non-root
`USERID`, `/root` is not traversable and `$HOME` remains `/root`.

```bash
TAG=latest
SSH_KEY_DIR="$HOME/.ssh" # Or a dedicated directory with id_ed25519 and known_hosts
docker run --rm \
  -e "USERID=$(id -u):$(id -g)" \
  -e 'GIT_SSH_COMMAND=ssh -i /tmp/pct-ssh/id_ed25519 -o IdentitiesOnly=yes -o UserKnownHostsFile=/tmp/pct-ssh/known_hosts' \
  -v "$SSH_KEY_DIR:/tmp/pct-ssh:ro" \
  -v "$PWD:/lint" -w /lint \
  ghcr.io/antonbabenko/pre-commit-terraform:$TAG run -a
```

Adjust `id_ed25519` if your key has a different name. The key and
`known_hosts` must be readable by the container UID/GID. Keep the key mount
read-only, do not commit private keys to the repository, and prefer a
read-only deploy key with access only to the required module repositories.

Verify host keys through your Git provider's published fingerprints or your
organization's existing `known_hosts` source. Avoid disabling
`StrictHostKeyChecking`, since that removes protection against host
impersonation.

After Terraform can clone the module sources, run `terraform_validate`
normally; its `terraform init` step uses the SSH configuration provided above.
