# Evaluation summary

Model: `gemini-3.5-flash-lite`. Same model, output schema and account lookup context for both versions.

| | Baseline | RAG |
|---|---|---|
| Correct status | 7/8 | 8/8 |
| Claims supported by inputs (yes) | 5/8 | 8/8 |
| Expected evidence in top 3 retrieved | n/a | 8/8 |
| Median latency | 2480 ms | 5966 ms |
| Runs that failed (API errors, not counted) | 0 | 0 |

Wrong status: D3 baseline (recommend, expected escalate)
