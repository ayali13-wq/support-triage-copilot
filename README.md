# Support Triage Copilot

An AI-powered triage tool that takes a customer support ticket and returns a structured recommendation for the support engineer: **recommend**, **needs_info**, or **escalate**. When escalation is warranted, the tool prepares a draft for the engineer to approve or reject before it is saved.

## Setup

**Requirements:** Python 3.12+, a free [Google AI Studio](https://aistudio.google.com/apikey) API key and a
free [Supabase](https://supabase.com) project. Docker Desktop only for the optional Temporal part.

**1. Install the packages**

```bash
git clone https://github.com/ayali13-wq/support-triage-copilot.git
cd support-triage-copilot
python -m venv .venv
.venv\Scripts\activate            # Linux / macOS: source .venv/bin/activate
pip install -r requirements.txt
```

**2. Check it works without any keys** (approval and MCP tests use local files only)

```bash
python tests/test_approval.py      # 19 passed, 0 failed
python tests/test_mcp.py           # 8 passed, 0 failed
```

**What runs without keys.** Only the tests above. Triaging a ticket needs all three keys: Gemini answers,
and Supabase holds the knowledge base that retrieval searches (`kb_sections`). Supabase also stores approved
tickets (`tickets`); if that save cannot reach the database (no table, no write permission, Supabase down),
the ticket is saved to `tracker_data/tickets.json` instead and the UI shows a message.

**3. Create the vector database (once).** In your Supabase project open **SQL Editor > New query**, paste
the contents of [`supabase_setup.sql`](supabase_setup.sql) and click **Run**. It enables pgvector and creates
the `kb_sections` table (768-dimension embeddings) and the `match_sections` search function.

**4. Put your keys in `.env` (once).** Copy the example file and fill in your own values. The URL and key are
in Supabase under **Project Settings > API**; use the `service_role` key (or the `anon`/publishable key if row
level security is off for `kb_sections`).

```bash
copy .env.example .env             # Linux / macOS: cp .env.example .env
```

```
GEMINI_API_KEY=your-gemini-key
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_KEY=your-supabase-key
```

`.env` is in `.gitignore`, so it never goes to GitHub; only `.env.example` (no secrets) is committed.
Both the Python commands and Docker Compose read it, so there is nothing to type in each terminal.
A variable set in the terminal (`$env:NAME = "..."`) overrides the file. If a key is missing, the commands
stop and say which one.

**5. First run.** `python triage/app.py --case D1` splits the 12 knowledge-base documents into sections,
embeds them and uploads them to Supabase (safe to repeat), then triages D1. After that,
`--skip-upload` in the evaluation reuses the uploaded sections.

## Project structure

```
├── data/                   Case pack (knowledge base, accounts, eval cases)
│   ├── knowledge-base/     12 support documents (EXP, IMP, AUTH, BILL, INC, INT, OPS)
│   ├── mock/accounts.json  4 fictional customer accounts
│   └── eval/               8 development cases + CSV template
├── triage/                 Application code
│   ├── schema.py           Output schema validation and JSON parsing
│   ├── settings.py         Required keys from environment variables, with clear errors
│   ├── baseline.py         Baseline: ticket → model → validated result (no retrieval)
│   ├── rag.py              Section parser, embeddings, retrieval
│   ├── mcp_server.py       MCP server (stdio) with one read-only tool: lookup_account
│   ├── mcp_client.py       MCP client: starts the server, calls the tool, handles timeout
│   ├── tracker.py          Local ticket store (approval + idempotent save)
│   └── app.py              Full RAG triage: lookup → retrieve → model → validate
├── eval/
│   ├── run_eval.py         Runs all 8 cases through baseline and RAG, outputs CSV
│   └── results.csv         Evaluation results (generated)
├── tests/
│   ├── test_approval.py    Approval tests: 0/1/0/1 checks
│   └── test_mcp.py         MCP lookup tests: tool list, found, not found, timeout
├── Dockerfile              Image for the worker and the UI
├── docker-compose.yml      Temporal + worker + UI in one command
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

Expected output: 19 passed, 0 failed.

### Evaluation: baseline vs RAG

```bash
python eval/run_eval.py
```

Runs all 8 cases through both versions with the same model, output schema and account lookup context
(the MCP lookup runs once per case and both versions get its result). For each run it records whether the
status is correct, whether the answer's claims are supported by the inputs the model received (judged by the
same model, reason in `notes`), and the latency; for RAG also the retrieved and cited sections and whether
the expected sections were in the top 3. Writes `eval/results.csv` and `eval/summary.md` (counts and median latency).

**Failure diagnosis, before and after (D5):**

```bash
python eval/run_eval.py --before-fix --skip-upload   # RAG prompt without the D5 rule -> results_before_fix.csv, summary_before_fix.md
python eval/run_eval.py --skip-upload                # with the fix -> results.csv, summary.md
```

**Unseen cases (Lab 2):** paste one ticket per line into `eval/unseen-cases.txt`, then

```bash
python eval/run_eval.py --cases eval/unseen-cases.txt --name unseen --skip-upload
```

This writes `eval/results_unseen.csv` and `eval/summary_unseen.md` with both versions' status and the RAG
citations per case. A `.json` file in the development-cases format also works; with `expected` answers
it scores them like the development cases.

### Account lookup through MCP

The app looks up accounts through a real MCP server ([triage/mcp_server.py](triage/mcp_server.py)), started over
stdio by [triage/mcp_client.py](triage/mcp_client.py). The server exposes one read-only tool, `lookup_account`.

```bash
python triage/mcp_client.py A104   # found: Starter, scheduled exports off
python triage/mcp_client.py A999   # not_found
python tests/test_mcp.py           # tool list, found, not found, timeout (expected: 8 passed)
```

### Simulating a timeout

With `SIMULATE_TIMEOUT=1` the MCP tool hangs; the client gives up after 5 seconds and the app
continues with outcome `timeout`. For the Temporal path, set it in the worker's terminal before starting the worker.

```bash
# Windows PowerShell
$env:SIMULATE_TIMEOUT = "1"
python triage/app.py --case D1

# Then reset
$env:SIMULATE_TIMEOUT = "0"
```

## Temporal workflow and UI (optional bonus)

### Run everything with Docker Compose

Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) and start it. With your keys in
`.env` (Setup, step 4), run:

```powershell
docker compose up -d --build
```

This starts three containers:

| Service | What it is | Address |
|---|---|---|
| `temporal` | Temporal dev server; its database is on the `temporal-dev-data` volume, so workflows survive restarts | `localhost:7233`, Web UI http://localhost:8233 |
| `worker` | `triage/worker.py`: runs the workflows and activities (Gemini, Supabase, MCP lookup, tracker) | |
| `ui` | `triage/streamlit_app.py`: start tickets, approve drafts, ask the agent | http://localhost:8501 |

The worker and the UI get the keys from `.env` (`env_file` in `docker-compose.yml`); they are not
copied into the image (`.dockerignore` leaves `.env` out).

**Where approved tickets go.** The worker saves each approved ticket to the Supabase table `tickets`
(created by `supabase_setup.sql`; `draft_id` is the primary key). If the database cannot be used,
for example no Supabase keys, no table or no write permission, the ticket is saved to
`tracker_data/tickets.json` instead, and the UI says so: a warning on the approved run, and
"Saved in local JSON" under the ticket counter. `tracker_data/` is shared with your computer.
Running the worker and UI in containers also avoids Windows Smart App Control, which can block the
Temporal SDK's native library when it runs directly on Windows.

```powershell
docker compose logs -f worker        # follow the worker log (Ctrl+C stops following, not the worker)
docker compose ps                    # status of the three containers
docker compose stop                  # stop everything (start again with: docker compose up -d)
```

After changing code, run `docker compose up -d --build` again. Without Docker, the same programs run
directly with `python triage/worker.py` and `streamlit run triage/streamlit_app.py` (set `TEMPORAL_ADDRESS`
if the server is not on `localhost:7233`).

### Bonus demo: restart while pending, failure after write

1. In the UI, run D3. It stops at `waiting_approval`.
2. Restart the worker with the failure hook on:
   `$env:SIMULATE_SAVE_FAILURE = "1"; docker compose up -d worker`
   The draft is still waiting after the restart.
3. Approve in the UI. The save activity writes the ticket, then fails on attempt 1; Temporal retries it
   (visible in the Web UI, http://localhost:8233), and the retry finds the same `draft_id` and does not write again.
4. Check `tracker_data/tickets.json`: one ticket. Turn the hook off again:
   `$env:SIMULATE_SAVE_FAILURE = "0"; docker compose up -d worker`

## Demo commands (3-minute walkthrough)

Before the demo: Docker Desktop is running and `docker compose up -d` has started Temporal, the worker
and the UI (see "Run everything with Docker Compose").

```bash
# 1. Grounded result (D1): Starter plan, no scheduled exports -> recommend, cites EXP-01#format-entitlement
python triage/app.py --case D1

# 2. A failure and its fix (D5): recommend before the fix, needs_info after
python triage/app.py --case D5 --before-fix
python triage/app.py --case D5

# 3. Approval step (D3): in the UI (http://localhost:8501) pick D3 and Start triage. The draft waits
#    in the Current run card with title, summary, reason, evidence and account; the "Ticket store"
#    count does not change until you click Approve, then goes up by one (in Supabase, or in
#    tracker_data/tickets.json if the database is unavailable). Approving the same draft again adds nothing.
#    The approve Signal is visible in the Temporal UI (http://localhost:8233), Event History.
python -c "import sys; sys.path.insert(0,'triage'); import tracker; print(tracker.storage_status())"
python tests/test_approval.py
```

## Model

Default: `gemini-3.5-flash-lite` via Google AI Studio (free tier).
Override with `$env:GEMINI_MODEL = "model-name"`.
The same model is used for both baseline and RAG to keep the comparison fair.
