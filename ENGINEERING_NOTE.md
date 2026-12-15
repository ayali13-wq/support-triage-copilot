# Engineering Note

## Initial plan

The goal was a fixed-workflow triage pipeline: extract an account ID → look up the account → retrieve relevant document sections → send everything to the model → validate the output. I chose a fixed workflow over a tool-calling loop for three reasons:

1. **Predictability.** Every ticket follows the same steps, making it easier to debug and demonstrate.
2. **Cost and latency.** A single model call per ticket keeps latency under 2 seconds and avoids runaway loops.
3. **The assignment says a fixed workflow earns full credit.** A loop adds complexity without changing the outcome for these eight cases.

## Why this workflow

The pipeline has five stages, each with a clear responsibility:

1. **Account lookup (MCP).** An MCP server (`mcp_server.py`, stdio) exposes one read-only tool, `lookup_account`, backed by `accounts.json`. The app's MCP client (`mcp_client.py`) starts the server, calls the tool, and maps the answer to found, not found, or timeout (the client stops waiting after 5 seconds; `SIMULATE_TIMEOUT=1` makes the tool hang). The workflow is fixed: the lookup runs whenever the ticket contains an account ID, and the result is injected into the prompt as plain text so the model can reason about the customer's plan.

2. **Document retrieval (RAG).** The 12 knowledge-base documents are split into 24 sections by their `##` headings. Each section is embedded once with `gemini-embedding-001`. At query time the ticket is embedded and the three closest *current* sections are returned. Archived sections (like `BILL-00`) are filtered out so the model never cites superseded policy.

3. **Model call.** The ticket text, retrieved sections, and account context are sent together. The system prompt defines the output schema and the rules: cite only provided sections, use `needs_info` when a question must be asked, and ignore archived documents.

4. **Validation.** The JSON response is checked against the schema: status must be one of three values, summary must be non-empty, and `needs_info` requires a question while other statuses require a `next_action`. Every cited evidence ID is verified against the retrieved set; invented citations are removed. If validation fails, the model gets one retry; after that, a safe `needs_info` fallback is returned.

5. **Approval and storage.** When the status is `escalate`, a draft is prepared with a stable `draft_id` derived from the case ID, status, evidence, and account. The draft is shown to the operator. Only an explicit approval saves it to the JSON store. The same `draft_id` prevents duplicate tickets — approving twice creates one record.

## Failure diagnosis: D5

**The problem.** D5 ("SSO keeps sending me back to the sign-in screen") should return `needs_info` because the identity provider and error message are unknown. The RAG version retrieved the correct section (`AUTH-02#login-loop`), which says "collect the identity provider name and the exact error before diagnosing." However, the model returned `recommend` with a `next_action` that said "ask the user for the identity provider." It understood it needed to ask, but classified the response as a recommendation instead of a request for information.

**The fix.** I added one rule to the system prompt:

> If you need to ask the customer a question before you can diagnose the issue (e.g. missing details like identity provider, error message, account ID), set status to "needs_info" and put the question in the "question" field. Do NOT use "recommend" with a next_action that asks the customer a question.

**Result.** D5 changed from `recommend` to `needs_info`, with no other case changing. The rule is a separate constant (`D5_FIX_RULE` in `app.py`), so the before and after runs are reproducible: `python eval/run_eval.py --before-fix` and `python eval/run_eval.py`.

## Coding-assistant suggestion I reviewed and revised

While building the retrieval module, the coding assistant (Claude) initially hardcoded the embedding model name as `text-embedding-004`. When I ran the code, the Google API returned a 404 error because that model is no longer available for new users. I listed the available models (`gemini-embedding-001`, `gemini-embedding-2`) and updated the code to use `gemini-embedding-001`.

Similarly, the assistant initially wrote the model call using the Anthropic (Claude) API. Since I had a Google AI Studio key, I had to switch to the `google-genai` package. The assistant used `gemini-2.5-flash` as the default model, which also returned a 404. Google's error message recommended `gemini-3.5-flash-lite`, so I updated the default.

**Lesson:** API model names change frequently. Hardcoding them without a fallback or a way to list available models leads to failures that are easy to miss in development but break in production. The code now reads the model name from an environment variable with a sensible default, making it easy to switch without editing code.

## Evaluation summary

Both versions use the same model, output schema and account lookup context: the MCP lookup runs once per
case and its result goes to the baseline and to RAG, so the comparison isolates the effect of retrieval.
Each answer is also checked for whether its claims are supported by the inputs the model received.

|                                   | Baseline | RAG before fix | RAG after fix |
|-----------------------------------|----------|----------------|---------------|
| Correct status                    | 7/8      | 7/8            | 8/8           |
| Claims supported by inputs (yes)  | 5/8      | 8/8            | 8/8           |
| Expected evidence in top 3        | n/a      | 8/8            | 8/8           |
| Median latency                    | 2,480 ms | 3,842 ms       | 5,966 ms      |

The baseline gets most statuses right once it has the account context, but it misses D3 (it suggests a
retry instead of escalating, because it does not know the 4-hour threshold) and in 3 cases it states
policies that are not in its inputs (queue delays in D2, CSV limits in D4, who may download invoices in D6).
RAG grounds every claim in a retrieved section.

The numbers are in `eval/summary.md` (after the fix) and `eval/summary_before_fix.md` (before), generated by
`python eval/run_eval.py` and `python eval/run_eval.py --before-fix`. Per-case rows are in the matching CSV files.

RAG is slower because it makes an additional embedding call and a database search, but it is more accurate
and every recommendation is grounded in a cited document section.
