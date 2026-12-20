# Evaluation summary

Model: `gemini-3.5-flash-lite`. Same model, output schema and account lookup context for both versions.

| | Baseline | RAG |
|---|---|---|
| Correct status | 6/8 | 8/8 |
| Claims supported by inputs (yes) | 6/8 | 8/8 |
| Expected evidence in top 3 retrieved | n/a | 8/8 |
| Median latency | 2865 ms | 4419 ms |
| Runs that failed (API errors, not counted) | 0 | 0 |

Wrong status: D3 baseline (recommend, expected escalate), D4 baseline (needs_info, expected recommend)

| Case | Baseline status | RAG status | RAG citations |
|---|---|---|---|
| D1 | recommend | recommend | EXP-01#format-entitlement EXP-01#what-to-offer |
| D2 | recommend | recommend | EXP-03#normal-window |
| D3 | recommend | escalate | EXP-02#stuck-job EXP-03#escalation-threshold |
| D4 | needs_info | recommend | IMP-01#missing-email-header |
| D5 | needs_info | needs_info | AUTH-02#login-loop |
| D6 | recommend | recommend | BILL-02#member-access |
| D7 | recommend | recommend | BILL-01#review-window BILL-01#billing-decision |
| D8 | needs_info | needs_info | EXP-02#disabled-controls |
