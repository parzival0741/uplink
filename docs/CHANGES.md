# Change control and releases

## Propose and review

1. Start a short-lived branch from current main. Record the affected service, problem, acceptance checks and rollback plan in the pull request. Use synthetic data. Keep sensitive findings out of public issues and CI output.
2. Update tests, relevant guides and the roadmap. For API changes update the route inventory, authorization and failure cases. For charts render existing and provisioned storage, test an upgrade and verify rollback. For schema changes identify the last backward-compatible version before rollout.
3. Review the exact diff and latest CI commit. Require independent review for changes to credentials, access, CI permissions, storage deletion or migrations. Reviewers should check old clients, revoked access and failure behavior. Record reviewer and risk decisions.
4. Configure a GitHub ruleset on main for pull requests, the checks job, resolved conversations, no force pushes or deletion and stale approval dismissal. Require a second maintainer for protected changes when available. Verify enforcement with a disposable test branch. A template or green run alone does not enforce this policy.

## Test

Use a clean environment with tests/requirements.txt, Chromium, Helm and the required native clients. Run `make check`. Run `make test-postgres` and `make test-recovery` only against disposable databases as described in [Testing](TESTING.md). Run `make security` from a full Git checkout with Gitleaks 8.30.1 and pip-audit 2.10.1 installed separately. The dependency audit sends package names and versions to the public advisory service. Use only an isolated public-dependency environment.

The secret check covers fetched history and the working tree. Investigate detections privately. Revoke exposed credentials before remediation. Never add a broad ignore rule to make a check green. Review dependency alerts and rerun tests on the fixed build. These scans cannot certify the absence of secrets or cover container OS packages, external providers and live cluster configuration.

## Release and recovery

- Record commit, chart and immutable image digests, dependency evidence, approver, migration plan, maintenance window and rollback owner. Use a versioned chart and images for runtime changes.
- Verify independent backup and key access. Restore a recent snapshot into an isolated target for changes affecting persisted state. Compare catalog counts, content digests, identity behavior and package pulls.
- Stage before rollout. Monitor readiness, denials, 5xx rates, latency, worker failures and capacity. Stop on data mismatch, unexpected access or migration failure. Preserve logs without credentials.
- Roll back to the recorded chart revision only when storage and schema remain compatible. Otherwise stop writers, isolate the failed target and recover into fresh storage using [Backups](BACKUPS.md). Verify integrity before routing clients. Never restore revoked credentials as a shortcut.
- Record results, deviations and open risks in [Verification](VERIFICATION.md). Recheck access and backup freshness after rollout. Update the support matrix and release notes before publishing a stable tag.
