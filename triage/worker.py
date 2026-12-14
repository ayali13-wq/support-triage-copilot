"""Temporal worker: starts a local dev server on port 7233 and registers workflows."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from workflows import (
    TriageWorkflow,
    activity_lookup_account,
    activity_retrieve_sections,
    activity_call_model,
    activity_validate_result,
    activity_answer_question,
    activity_save_ticket,
)

TASK_QUEUE = "triage-queue"
TEMPORAL_PORT = 7233


async def main():
    print("Starting Temporal dev server...", flush=True)
    env = await WorkflowEnvironment.start_local(port=TEMPORAL_PORT)
    print(f"Temporal server running on localhost:{TEMPORAL_PORT}", flush=True)

    worker = Worker(
        env.client,
        task_queue=TASK_QUEUE,
        workflows=[TriageWorkflow],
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
    print("Ready! Now run: streamlit run streamlit_app.py", flush=True)
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())
