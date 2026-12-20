# Evaluation summary

Model: `gemini-3.5-flash-lite`. Same model, output schema and account lookup context for both versions.

| | Baseline | RAG |
|---|---|---|
| Correct status | 6/10 | 10/10 |
| Claims supported by inputs (yes) | 8/10 | 10/10 |
| Expected evidence in top 3 retrieved | n/a | 9/10 |
| Median latency | 2319 ms | 4160 ms |
| Runs that failed (API errors, not counted) | 0 | 0 |

Wrong status: U1 baseline (recommend, expected escalate), U2 baseline (escalate, expected needs_info), U5 baseline (needs_info, expected recommend), U8 baseline (recommend, expected escalate)

| Case | Baseline status | RAG status | RAG citations |
|---|---|---|---|
| U1 | recommend | escalate | EXP-02#disabled-controls |
| U2 | escalate | needs_info | EXP-02#stuck-job EXP-03#escalation-threshold |
| U3 | recommend | recommend | BILL-01#review-window |
| U4 | needs_info | needs_info | IMP-01#duplicate-emails |
| U5 | needs_info | recommend | IMP-01#duplicate-emails |
| U6 | recommend | recommend | AUTH-01#expired-invitation |
| U7 | escalate | escalate | INC-01#when-to-escalate |
| U8 | recommend | escalate | INT-01#documentation-scope |
| U9 | needs_info | needs_info | EXP-02#disabled-controls |
| U10 | recommend | recommend | EXP-03#normal-window |
