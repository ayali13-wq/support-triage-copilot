# Engineering Note

## Initial plan and why this workflow

A fixed pipeline, not a tool-calling loop: every ticket takes the same steps, which is easier to debug and demo, uses one model call, and earns full credit.

1. **Account lookup (MCP).** A read-only stdio MCP server (`mcp_server.py`) exposes `lookup_account` over `accounts.json`. The client maps the answer to found / not found / timeout (5 s; `SIMULATE_TIMEOUT=1` forces it) and adds it to the prompt.
2. **Retrieval.** The 12 documents are split into 24 sections by `##` heading and embedded with `gemini-embedding-001`. The top 3 *current* sections are retrieved; archived policy (`BILL-00`) is filtered out.
3. **Model call and validation.** The prompt defines the schema. Code checks status, summary, and `question` / `next_action`, drops any citation that was not retrieved, retries once, then falls back to a safe `needs_info`.
4. **Approval.** An `escalate` result becomes a draft whose `draft_id` is derived from the case ID and ticket text, never from model output. Only an operator's approval (a Temporal Signal) saves it, to the Supabase table `tickets`; the same `draft_id` blocks duplicates. If the database cannot be used, the ticket goes to `tracker_data/tickets.json` and the UI shows a warning.

## Failure diagnosis: D5

D5 ("SSO keeps sending me back to the sign-in screen") should be `needs_info`. RAG retrieved the right section (`AUTH-02#login-loop`), but the model returned `recommend` with a `next_action` of "ask the user for the identity provider": it knew to ask, but chose the wrong status.

**Fix:** one prompt rule (`D5_FIX_RULE` in `app.py`): if a question must be asked before diagnosing, use `needs_info` and put it in `question`. D5 flipped to `needs_info`; no other case changed. Reproduce with `python eval/run_eval.py --before-fix` and `python eval/run_eval.py`.

## Second failure: U1 (practice set)

U1 ("A308 can't turn on scheduled exports, the toggle is greyed out") should be `escalate`: A308 is Pro with the feature off, and `EXP-02#disabled-controls` says to "prepare a support follow-up". Retrieval and the account lookup were right, but the policy never says "escalate", so the model returned `recommend` or `needs_info`. Removing the D5 rule changed nothing (6 reruns). **Fix:** one more prompt rule: a policy that asks for a support follow-up means `escalate`. U1 flipped; all other 17 cases kept their status.

## Coding-assistant suggestion I reviewed and revised

The assistant hardcoded the embedding model `text-embedding-004` and the chat model `gemini-2.5-flash`; both returned 404 for my key. I listed the available models and switched to `gemini-embedding-001` and `gemini-3.5-flash-lite`, and the chat model is now read from `GEMINI_MODEL`. Lesson: model names change, so make them configurable and verify them against the live API.

## Evaluation summary

Same model, schema and account context for both versions, so the comparison isolates retrieval. Current prompt (both rules); D1–D8 are the assignment cases, U1–U10 a new practice set.

|                            | Baseline D1–D8 | RAG D1–D8 | Baseline U1–U10 | RAG U1–U10 |
|----------------------------|----------------|-----------|-----------------|------------|
| Correct status             | 6/8            | 8/8       | 6/10            | 10/10      |
| Claims supported by inputs | 6/8            | 8/8       | 8/10            | 10/10      |
| Expected evidence in top 3 | n/a            | 8/8       | n/a             | 9/10       |
| Median latency             | 2,865 ms       | 4,419 ms  | 2,319 ms        | 4,160 ms   |

The baseline misses D3 (it suggests a retry because it doesn't know the escalation threshold) and D4, and states unsupported policy in D2 and D6. Its numbers move between runs (7/8 status in an earlier run) even at temperature 0; RAG stayed at 8/8. RAG is slower because of the embedding call and vector search, but every claim is grounded in a cited section. Before the D5 fix RAG scored 7/8 (`eval/summary_before_fix.md`). Details: `eval/summary.md`, `eval/summary_practice.md` and the matching CSVs.
