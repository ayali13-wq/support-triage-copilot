# Evaluation summary (RAG before the D5 fix)

Model: `gemini-3.5-flash-lite`. Same model, output schema and account lookup context for both versions.

| | Baseline | RAG |
|---|---|---|
| Correct status | 7/8 | 7/8 |
| Claims supported by inputs (yes) | 4/8 | 8/8 |
| Expected evidence in top 3 retrieved | n/a | 8/8 |
| Median latency | 3014 ms | 3842 ms |
| Runs that failed (API errors, not counted) | 0 | 0 |

Wrong status: D3 baseline (recommend, expected escalate), D5 rag (recommend, expected needs_info)
