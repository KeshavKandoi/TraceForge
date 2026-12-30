# Repository access

In TraceForge open the retained frame at the exact 40-hex release SHA. The source adapter returns the enclosing Python or JS/TS routine, branch nesting, exit count and call names as static evidence. Enter the earlier SHA in Compare release. Priority favors an overlap with the supplied line (including hunk context), then the file and then a dependency manifest. GitHub can truncate patch hunks. The API reviews at most 50 files. Confirm exact source lines and deployment identity before requesting a replay. No automated pushes or PRs are enabled.

For the Render API image use the root context and apps/api/Dockerfile.tinybird. The pinned TypeScript parser reads source from stdin in a memory-limited subprocess with a restricted environment. No private repository code is imported. Trace source review supports release comparisons and download of the reviewed JSON for manual isolated replay. GitHub patches can contain private source. Keep them local.

Disabled by default. Bind only repositories whose complete Python contents every workspace member may inspect. The access boundary is the workspace. A reviewer can request a path beyond those present in a stack. A filename and line do not prove source correspondence.

1. Create a GitHub App under your GitHub account/organization with **Repository contents: Read-only** permission, install it on the target private or public repository, and record its numeric `installation_id` and generate a short-lived installation token (`ghs_...`). Set `TRACEFORGE_GITHUB_INSTALLATIONS` in backend secret storage to a JSON object keyed by workspace ID (use `""` for a single-user server):
   ```json
   {
     "<workspace_id>": {
       "repository": "owner/repo",
       "installation_id": 123456,
       "installation_token": "ghs_...",
       "expires_at": "2026-12-31T00:00:00Z",
       "permissions": {"contents": "read"},
       "private": true
     }
   }
   ```
   Operators must refresh short-lived tokens externally before `expires_at` (`401` is returned when expired).
2. `GET /api/v1/source/review` checks exact commit SHA (`git/commits/{sha}`), reads single relative Python or JS/TS files at that exact commit (`contents/{path}?ref={sha}` with redirects disabled, a 64 KB cap, and 2 concurrent slots), and runs AST repair checks (`propose` / `propose_fetch.cjs`). `GET /api/v1/source/diff?base=<40>&head=<40>` retrieves bounded commit diffs (`compare/{base}...{head}`). `repository.map_stack_frame()` safely maps container/file stack paths to repo-relative files while rejecting traversal and `.git/` paths.
3. For release tracking, configure a >=32-character secret in `TRACEFORGE_GITHUB_WEBHOOK_SECRET` and signed `deployment_status` deliveries to `POST /webhooks/github`. HMAC-SHA256 (`X-Hub-Signature-256`) and replay protection (`X-GitHub-Delivery` bounded TTL cache, returning `409` on duplicate deliveries) are enforced. Rate limits (`429` / `403 X-RateLimit-Remaining: 0`) propagate `429` with `Retry-After`, and expired/unauthorized upstream tokens return `401`/`403`.

Automated tests in `tests/test_repository.py` and `tests/test_resolution.py` validate all 12 controls using real local `git` repositories and mocked GitHub API transports. **No live GitHub App account or repository test was executed yet**; live integration remains unverified until an operator connects real GitHub App credentials and runs a manual authorized repository check.

Reference links for [installation tokens](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app) and [webhook validation](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries).
