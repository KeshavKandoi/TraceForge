# Local verification

Only use a sanitized, trusted fixture repository. Audit the tracked tree and candidate JSON first. The fixture must contain tests/test_reproduction.py and a separate regression suite. Prepare an offline local image containing tar, Python, pytest and fixture dependencies. Review the Docker daemon and image independently. No API call executes this script.

```sh
python scripts/verify_candidate.py /path/to/reviewed.json sha256:FULL_LOCAL_IMAGE_ID --approve
```

The script constructs two tracked-file archives from the specified commit and line precondition. It runs syntax, reproduction and regression checks with fresh containers, network disabled, no host mounts, a read-only root, constrained writable temporary storage, a non-root user, a 45 second timeout per check and cleanup. It suppresses test output and emits exit statuses and elapsed durations. A failing reproduction followed by success with green regressions is a fixture result only. A pytest exit status does not establish fault identity or protect against deceptive test code. Do not run adversarial repositories in this development harness.

Docker execution remains unverified. tests/test_verification.py checks revision handling and classification with simulated outcomes. tests/test_evidence.py checks closure on a controlled read fixture in both success and failure branches. Hosted isolation, dependency scanning, application-level benchmarks, artifact attestation and dashboard verification are pending.
