# Engineering Note

## Initial plan and why this workflow

A fixed pipeline, not a tool-calling loop: every ticket takes the same steps, which is easier to debug and demo, uses one model call, and earns full credit.

1. **Account lookup (MCP).** A read-only stdio MCP server (`mcp_server.py`) exposes `lookup_account` over `accounts.json`. The client maps the answer to found / not found / timeout (5 s; `SIMULATE_TIMEOUT=1` forces it) and adds it to the prompt.
2. **Retrieval.** The 12 documents are split into 24 sections by `##` heading and embedded with `gemini-embedding-001`. The top 3 *current* sections are retrieved; archived policy (`BILL-00`) is filtered out.
3. **Model call and validation.** The prompt defines the schema. Code checks status, summary, and `question` / `next_action`, drops any citation that was not retrieved, retries once, then falls back to a safe `needs_info`.
4. **Approval.** An `escalate` result becomes a draft whose `draft_id` is derived from the case ID and ticket text, never from model output. Only an operator's approval writes it to the JSON store; the same `draft_id` blocks duplicates.

## Failure diagnosis: D5

D5 ("SSO keeps sending me back to the sign-in screen") should be `needs_info`. RAG retrieved the right section (`AUTH-02#login-loop`), but the model returned `recommend` with a `next_action` of "ask the user for the identity provider": it knew to ask, but chose the wrong status.

**Fix:** one prompt rule (`D5_FIX_RULE` in `app.py`): if a question must be asked before diagnosing, use `needs_info` and put it in `question`. D5 flipped to `needs_info`; no other case changed. Reproduce with `python eval/run_eval.py --before-fix` and `python eval/run_eval.py`.

## Coding-assistant suggestion I reviewed and revised

The assistant hardcoded the embedding model `text-embedding-004` and the chat model `gemini-2.5-flash`; both returned 404 for my key. I listed the available models and switched to `gemini-embedding-001` and `gemini-3.5-flash-lite`, and the chat model is now read from `GEMINI_MODEL`. Lesson: model names change, so make them configurable and verify them against the live API.

## Evaluation summary

Same model, schema and account context for both versions, so the comparison isolates retrieval.

|                            | Baseline | RAG before fix | RAG after fix |
|----------------------------|----------|----------------|---------------|
| Correct status             | 7/8      | 7/8            | 8/8           |
| Claims supported by inputs | 5/8      | 8/8            | 8/8           |
| Expected evidence in top 3 | n/a      | 8/8            | 8/8           |
| Median latency             | 2,480 ms | 3,842 ms       | 5,966 ms      |

The baseline misses D3 (it suggests a retry because it doesn't know the escalation threshold) and states unsupported policy in D2, D4 and D6. RAG is slower because of the embedding call and vector search, but every claim is grounded in a cited section. Details: `eval/summary.md`, `eval/summary_before_fix.md` and the matching CSVs.
