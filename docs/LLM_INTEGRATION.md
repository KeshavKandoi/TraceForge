# Optional checklist ordering

Provider responses are constrained to a permutation of supported diagnostic rules, allowed evidence identifiers and one approved next check. The API looks up matching recorded spans, contradicting observations and open questions locally and shows these as a diagnostic plan. The model cannot request arbitrary URLs, SQL, filesystem access, GitHub writes, command execution or verifier signatures. Application source and historical patches remain under manual review. The adapter omits raw summaries even after screening. Consent is per request. API traffic for provider-bound deployments must be reviewed separately.

The signed-in dashboard supports a workspace default or a one-request provider, model and key. The browser sends the transient key through the web proxy to the trusted API with explicit consent. The input clears after submission. Exclude request headers from logging and monitoring. Invalid overrides are rejected. Local ordering remains available when integrations are disabled.

Disabled by default. A workspace operator can explicitly opt in by placing TRACEFORGE_ADVISORS in the API secret manager. The value is a JSON mapping of workspace ID to an object with enabled (true), provider (gemini, groq or openrouter), model (the exact approved model identifier) and key (operator-provided account secret). Do not expose it to browser builds. Do not enable a paid model for a zero-budget deployment. Disable with an empty mapping.

POST /api/v1/advisor/{trace_id} requires workspace authorization and x-traceforge-consent set to diagnostic-rule-ids. In a signed-in trace, the optional ordering control appears when two distinct checklist rules match. The server recomputes the evidence and sends fixed rule IDs and their hard-coded descriptions only. Model output must be an exact permutation of those IDs. The adapter cannot invoke tools or generate trusted evidence. The server retains the original order on error. Provider identity and quotas are set by the operator.

Limits per API process include two concurrent calls, one attempt per minute per tracked workspace, a longer cooldown after repeated failures, a bounded 256-entry history, a five-second deadline and 16 KiB output cap. No key management UI or per-member BYOK vault exists. Models can infer the categories of a failure from the vocabulary. Live access, account contracts, token balances and model availability remain unverified.

## Operator references

Review the current model and region in the provider account before enabling a workspace. The documentation describes service-level behavior. Project-specific quotas and data terms may differ.

- Gemini [compatible API](https://ai.google.dev/gemini-api/docs/openai), [limits](https://ai.google.dev/gemini-api/docs/rate-limits), [terms and data use](https://ai.google.dev/gemini-api/terms).
- Groq [compatibility](https://console.groq.com/docs/openai), [limits](https://console.groq.com/docs/rate-limits), [data handling](https://console.groq.com/docs/your-data), [terms](https://groq.com/terms-of-use).
- OpenRouter [API](https://openrouter.ai/docs/api/reference/overview), [limits](https://openrouter.ai/docs/api/reference/limits), [data handling](https://openrouter.ai/docs/guides/privacy/data-collection), [terms](https://openrouter.ai/terms). The adapter requests zero-retention providers with data collection denied.
