# Local verification

Use --project-checks for strict local candidate checks. Resolution signing requires them. Provision the pinned offline image with mypy, Bandit and pytest for Python or TypeScript, Semgrep and /opt/policy/javascript.yml for JavaScript. Include trusted project contracts in tests/test_contracts.py or tests/contracts.cjs. Missing checks block signing. The SQLite lock replay validates fixture behavior only. Full project-image verification remains pending.


Only use a sanitized, trusted fixture repository. Audit the tracked tree and candidate JSON first. The fixture must contain tests/test_reproduction.py and a separate regression suite for Python, or the Node fixtures listed below for JavaScript. Prepare an offline local image containing tar, Python, pytest and fixture dependencies. Review the Docker daemon and image independently. No API call executes this script.

```sh
python scripts/verify_candidate.py /path/to/reviewed.json sha256:FULL_LOCAL_IMAGE_ID --approve
```

The script constructs two tracked-file archives from the specified commit and line precondition. It runs syntax, reproduction and regression checks with fresh containers, network disabled, no host mounts, a read-only root, constrained writable temporary storage, a non-root user, a 45 second timeout per check and cleanup. It suppresses test output and emits exit statuses and elapsed durations. A failing reproduction followed by success with green regressions is a fixture result only. A pytest exit status does not establish fault identity or protect against deceptive test code. Do not run adversarial repositories in this development harness.

## Signed recovery

[Local replay evidence](VALIDATION_REPORT.md) covers nine fixtures and one deliberately incorrect change. Review the commit, application code, fixture assertions, image and exact proposed diff. Behavioral signing requires an independently trusted operator. Keep TRACEFORGE_VERIFIER_SECRET (at least 32 random bytes) on the API and trusted host only. The test container receives no signing key.

Supply a complete reviewed resolution including all optional defaults, the exact generated patch_diff including whitespace and verification_level set to behaviorally_verified. Omit receipt. Pass the candidate envelope with revision and candidate to the local runner.

```sh
python scripts/verify_candidate.py reviewed.json "$IMAGE_ID" --repo "$FIXTURE" --approve --workspace "$WORKSPACE" --incident "$INCIDENT" --resolution resolution.json > replay.json
jq -s '.[0] + {receipt: .[1].receipt}' resolution.json replay.json > signed.json
```

Proceed only after successful runner exit. Paste signed.json into the incident recovery form. The API validates the signed claim, workspace, incident, revision, image, result digest and age within 24 hours. JavaScript fixtures require Node, tests/reproduction.cjs and tests/regression.cjs.

## Manual Actions replay

Configure required reviewers on the patch-verification environment. Set TRACEFORGE_VERIFICATION_REPOSITORY to the approved public fixture slug and TRACEFORGE_VERIFICATION_IMAGE to a reviewed public image pinned by digest. Dispatch from the trusted default branch with the matching repository, full SHA and reviewed base64 JSON. Inputs must be safe to disclose. The workflow checks out the pinned fixture with credentials removed and runs tests in the isolated verifier. It has no signing key. Hosted execution remains pending approval.


The source review panel downloads a JSON envelope with revision and candidate for the CLI. Keep private diffs out of public repository inputs. Python uses a whole-file unified diff. JavaScript uses the exact reviewed replacement hunk, including file name and line numbers. An altered displayed edit fails closed. Both paths can issue receipts after isolated reproduction and passing checks on a trusted host. The JS runner needs a pinned Node image, tar and separate CommonJS reproduction and regression suites. TypeScript parsing is available for proposals. The Node check command cannot verify arbitrary TypeScript projects.
