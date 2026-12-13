# Support Triage Copilot

An AI-powered triage tool that takes a customer support ticket and returns a structured recommendation for the support engineer: **recommend**, **needs_info**, or **escalate**. When escalation is warranted, the tool prepares a draft for the engineer to approve or reject before it is saved.

## Setup

**Requirements:** Python 3.12+, a Google AI Studio API key.

```bash
pip install -r requirements.txt
```

Set your API key (must be done in every new terminal window):

```bash
# Windows PowerShell
$env:GEMINI_API_KEY = "your-key"

# Linux / macOS
export GEMINI_API_KEY="your-key"
```

## Project structure

```
├── data/                   Case pack (knowledge base, accounts, eval cases)
│   ├── knowledge-base/     12 support documents (EXP, IMP, AUTH, BILL, INC, INT, OPS)
│   ├── mock/accounts.json  4 fictional customer accounts
│   └── eval/               8 development cases + CSV template
├── triage/                 Application code
│   ├── schema.py           Output schema validation and JSON parsing
│   ├── baseline.py         Baseline: ticket → model → validated result (no retrieval)
│   ├── rag.py              Section parser, embeddings, retrieval
│   ├── mcp_server.py       Read-only account lookup (MCP tool)
│   ├── tracker.py          Local ticket store (approval + idempotent save)
│   └── app.py              Full RAG triage: lookup → retrieve → model → validate
├── eval/
│   ├── run_eval.py         Runs all 8 cases through baseline and RAG, outputs CSV
│   └── results.csv         Evaluation results (generated)
├── tests/
│   └── test_approval.py    Approval tests: 0/1/0/1 checks
└── tracker_data/           Saved tickets (generated after approval)
```

## Running the app

### Baseline (no document retrieval)

```bash
python triage/baseline.py --case D4
```

### Full RAG version (retrieval + account lookup)

```bash
python triage/app.py --case D1
python triage/app.py --case D8
python triage/app.py --ticket "My CSV upload fails with IMPORT_101."
```

### Approval demo (D3: export stuck for 3 hours)

Run D3, which returns `escalate`:

```bash
python triage/app.py --case D3
```

Then run the approval tests to verify 0/1/0/1 behavior:

```bash
python tests/test_approval.py
```

Expected output: 11 passed, 0 failed.

### Evaluation: baseline vs RAG

```bash
python eval/run_eval.py
```

Runs all 8 cases through both versions. Saves results to `eval/results.csv` and prints a summary with correct counts and median latency.

### Simulating a timeout

```bash
# Windows PowerShell
$env:SIMULATE_TIMEOUT = "1"
python triage/app.py --case D1

# Then reset
$env:SIMULATE_TIMEOUT = "0"
```

## Demo commands (3-minute walkthrough)

```bash
# 1. Grounded recommendation (D1: account on Starter, lost exports)
python triage/app.py --case D1

# 2. Failure example (D5 before fix: returns recommend instead of needs_info)
#    See ENGINEERING_NOTE.md for the before/after analysis

# 3. Approval step (D3: escalation draft)
python triage/app.py --case D3
python tests/test_approval.py
```

## Model

Default: `gemini-3.5-flash-lite` via Google AI Studio (free tier).
Override with `$env:GEMINI_MODEL = "model-name"`.
The same model is used for both baseline and RAG to keep the comparison fair.
