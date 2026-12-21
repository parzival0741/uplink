#!/usr/bin/env bash
# Run from a full checkout with gitleaks, pip-audit and the project venv on PATH.
set -euo pipefail
if [[ $(git rev-parse --is-shallow-repository) != false ]]; then
  echo 'Full Git history required for secret scanning' >&2
  exit 1
fi
gitleaks git --redact --log-opts=--all --no-banner .
gitleaks dir --redact --no-banner .
inventory=$(mktemp)
trap 'rm -f "$inventory"' EXIT
# Include resolved transitive packages. Exclude editable or direct URL records
# by reading package metadata rather than passing install URLs to an auditor.
python -m pip list --format=freeze --disable-pip-version-check > "$inventory"
test -s "$inventory"
pip-audit --no-deps --disable-pip --strict --progress-spinner off -r "$inventory"
