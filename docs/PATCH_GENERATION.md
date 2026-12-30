# Local candidate review

The tenth pattern adds an explicit deadline to a restricted Python subprocess.run with literal arguments. It rejects shell settings, existing timeouts, dynamic argument expansion and shadowed module bindings. A timeout can interrupt useful work. Verify side effects, child cleanup and cancellation before accepting it. [Local replay](validation/process-timeout.json) measures the controlled signature and test harness. No branch, automatic edit or pull request is created by a review.

Run inside a trusted checkout. Use a full lowercase commit SHA. Commands emit private code and diffs on standard output. Keep the output outside the source tree and under user-only permissions.

```sh
python scripts/propose_timeout.py REVISION client.py 18 5
node scripts/propose_fetch.cjs REVISION client.ts 24 2000
```

Python supports a single unconfigured requests.get call and a restricted terminal file read. The latter requires a two-statement function. The Node tool uses the web TypeScript dependency and handles a single awaited literal fetch without options. The Python argument uses seconds, the fetch command milliseconds. Review runtime compatibility, name binding, exception handling and existing caller deadlines. Syntax validation cannot guarantee equivalence. The dashboard uses the Python engine through the [source adapter](GITHUB_INTEGRATION.md).

No general database release, retry-policy or asynchronous ownership transformation exists. Declined proposals require developer diagnosis. Only reviewed Python proposals use the local verifier format.
