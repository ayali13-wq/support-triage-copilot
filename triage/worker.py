"""Temporal worker: connects to a running Temporal server and registers workflows."""
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from temporalio.client import Client
from temporalio.worker import Worker

from workflows import (
    TriageWorkflow,
    AgentWorkflow,
    activity_lookup_account,
    activity_retrieve_sections,
    activity_call_model,
    activity_validate_result,
    activity_answer_question,
    activity_save_ticket,
)

TASK_QUEUE = "triage-queue"
# The Temporal server runs separately (in Docker, see README), with its database on a
# volume. Because the worker no longer owns the server, restarting the worker keeps
# pending workflows such as an escalation waiting for approval.
TEMPORAL_ADDRESS = os.environ.get("TEMPORAL_ADDRESS", "localhost:7233")


async def main():
    import settings
    settings.check_or_exit()  # the activities call Gemini and Supabase
    print(f"Connecting to Temporal server at {TEMPORAL_ADDRESS}...", flush=True)
    try:
        client = await Client.connect(TEMPORAL_ADDRESS)
    except Exception as e:
        sys.exit(
            f"Cannot reach Temporal at {TEMPORAL_ADDRESS}: {e}\n"
            "Start the server first (see README: 'Temporal server in Docker')."
        )
    print("Connected.", flush=True)

    worker = Worker(
        client,
        task_queue=TASK_QUEUE,
        workflows=[TriageWorkflow, AgentWorkflow],
        activities=[
            activity_lookup_account,
            activity_retrieve_sections,
            activity_call_model,
            activity_validate_result,
            activity_answer_question,
            activity_save_ticket,
        ],
    )
    print(f"Worker started on queue '{TASK_QUEUE}'", flush=True)
    print("Ready! Now run: streamlit run triage/streamlit_app.py", flush=True)
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())
