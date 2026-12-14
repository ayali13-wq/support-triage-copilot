"""Streamlit UI: submit tickets, view logs, approve/reject, and ask the agent."""
import asyncio
import json
import uuid

import streamlit as st
from temporalio.client import Client

from workflows import TriageInput, ApprovalSignal, AgentQuestion, TriageWorkflow

TASK_QUEUE = "triage-queue"


async def get_client():
    return await Client.connect("localhost:7233")


def run_async(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------

st.set_page_config(page_title="Support Triage Copilot", page_icon="🎫", layout="wide")
st.title("🎫 Support Triage Copilot")

# ---------------------------------------------------------------------------
# Session state
# ---------------------------------------------------------------------------

if "workflow_id" not in st.session_state:
    st.session_state.workflow_id = None
if "chat_history" not in st.session_state:
    st.session_state.chat_history = []

# ---------------------------------------------------------------------------
# Sidebar: load sample cases
# ---------------------------------------------------------------------------

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
DATA = Path(__file__).resolve().parent.parent / "data"


def load_cases():
    cases_file = DATA / "eval" / "development-cases.json"
    with open(cases_file, encoding="utf-8") as f:
        return json.load(f)


cases = load_cases()
case_map = {c["id"]: c for c in cases}

# ---------------------------------------------------------------------------
# Tab layout
# ---------------------------------------------------------------------------

tab_triage, tab_agent = st.tabs(["📋 Triage Workflow", "💬 Agent"])

# ===========================================================================
# TAB 1: Triage Workflow
# ===========================================================================

with tab_triage:
    col_input, col_logs = st.columns([1, 1])

    with col_input:
        st.subheader("Submit Ticket")

        selected_case = st.selectbox("Load a sample case:", ["(custom)"] + [c["id"] for c in cases])
        if selected_case != "(custom)":
            default_ticket = case_map[selected_case]["ticket"]
            default_case_id = selected_case
        else:
            default_ticket = ""
            default_case_id = ""

        case_id = st.text_input("Case ID:", value=default_case_id)
        ticket_text = st.text_area("Ticket text:", value=default_ticket, height=200)

        if st.button("🚀 Start Triage", type="primary", disabled=not (case_id and ticket_text)):
            async def start_workflow():
                client = await get_client()
                wf_id = f"triage-{case_id}-{uuid.uuid4().hex[:6]}"
                await client.start_workflow(
                    TriageWorkflow.run,
                    TriageInput(case_id=case_id, ticket=ticket_text),
                    id=wf_id,
                    task_queue=TASK_QUEUE,
                )
                return wf_id

            try:
                st.session_state.workflow_id = run_async(start_workflow())
                st.session_state.chat_history = []
                st.success(f"Workflow started: `{st.session_state.workflow_id}`")
            except Exception as e:
                st.error(f"Failed to start workflow: {e}")

    with col_logs:
        st.subheader("Workflow Logs")

        if st.session_state.workflow_id:
            async def query_workflow():
                client = await get_client()
                handle = client.get_workflow_handle(st.session_state.workflow_id)
                logs = await handle.query(TriageWorkflow.get_logs)
                status = await handle.query(TriageWorkflow.get_status)
                result = await handle.query(TriageWorkflow.get_result)
                return logs, status, result

            if st.button("🔄 Refresh"):
                pass  # just triggers rerun

            try:
                logs, wf_status, wf_result = run_async(query_workflow())

                # Status badge
                status_colors = {
                    "started": "🔵", "processing": "🟡",
                    "waiting_approval": "🟠", "completed": "🟢", "failed": "🔴",
                }
                st.markdown(f"**Status:** {status_colors.get(wf_status, '⚪')} {wf_status}")

                # Logs table
                for log in logs:
                    icon = {"ok": "✅", "running": "⏳", "error": "❌",
                            "waiting": "🔔", "skipped": "⏭️",
                            "approved": "✅", "rejected": "❌",
                            "found": "✅", "not_found": "⚠️", "timeout": "⏰"
                            }.get(log["status"], "ℹ️")
                    st.markdown(f"{icon} **{log['step']}** — {log['detail']}")

                # Result
                if wf_result:
                    st.subheader("Triage Result")
                    st.json(wf_result)

                # Approval buttons
                if wf_status == "waiting_approval":
                    st.warning("⚠️ This case requires human approval")
                    reviewer = st.text_input("Your name:", key="reviewer")
                    note = st.text_input("Note (optional):", key="approval_note")
                    col_approve, col_reject = st.columns(2)

                    with col_approve:
                        if st.button("✅ Approve", type="primary"):
                            async def approve():
                                client = await get_client()
                                handle = client.get_workflow_handle(st.session_state.workflow_id)
                                await handle.signal(TriageWorkflow.approve, ApprovalSignal(
                                    approved=True, reviewer=reviewer, note=note,
                                ))
                            run_async(approve())
                            st.rerun()

                    with col_reject:
                        if st.button("❌ Reject"):
                            async def reject():
                                client = await get_client()
                                handle = client.get_workflow_handle(st.session_state.workflow_id)
                                await handle.signal(TriageWorkflow.approve, ApprovalSignal(
                                    approved=False, reviewer=reviewer, note=note,
                                ))
                            run_async(reject())
                            st.rerun()

            except Exception as e:
                st.error(f"Cannot query workflow: {e}")
        else:
            st.info("Submit a ticket to see workflow logs here.")

# ===========================================================================
# TAB 2: Agent Chat
# ===========================================================================

with tab_agent:
    st.subheader("Ask the Support Agent")
    st.caption("Ask any question about the company's policies and the agent will answer based on the knowledge base.")

    # Show chat history
    for msg in st.session_state.chat_history:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            if msg.get("evidence_ids"):
                st.caption(f"📎 Sources: {', '.join(msg['evidence_ids'])}")

    # Chat input
    if prompt := st.chat_input("Ask a question about support policies..."):
        st.session_state.chat_history.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        with st.chat_message("assistant"):
            with st.spinner("Searching knowledge base..."):
                if st.session_state.workflow_id:
                    # Send as signal to running workflow
                    async def ask_via_workflow():
                        client = await get_client()
                        handle = client.get_workflow_handle(st.session_state.workflow_id)
                        req_id = uuid.uuid4().hex[:8]
                        await handle.signal(TriageWorkflow.ask_agent, AgentQuestion(
                            question=prompt, request_id=req_id,
                        ))
                        # Poll for answer
                        import time
                        for _ in range(30):
                            answers = await handle.query(TriageWorkflow.get_agent_answers)
                            for a in answers:
                                if a["request_id"] == req_id:
                                    return a
                            time.sleep(1)
                        return None

                    try:
                        result = run_async(ask_via_workflow())
                        if result:
                            st.markdown(result["answer"])
                            if result["evidence_ids"]:
                                st.caption(f"📎 Sources: {', '.join(result['evidence_ids'])}")
                            st.session_state.chat_history.append({
                                "role": "assistant", "content": result["answer"],
                                "evidence_ids": result["evidence_ids"],
                            })
                        else:
                            st.error("Timeout waiting for answer")
                    except Exception as e:
                        st.error(f"Error: {e}")
                else:
                    # Direct call without workflow
                    async def ask_direct():
                        from workflows import activity_answer_question
                        return await activity_answer_question(prompt)

                    try:
                        result = run_async(ask_direct())
                        st.markdown(result["answer"])
                        if result["evidence_ids"]:
                            st.caption(f"📎 Sources: {', '.join(result['evidence_ids'])}")
                        st.session_state.chat_history.append({
                            "role": "assistant", "content": result["answer"],
                            "evidence_ids": result["evidence_ids"],
                        })
                    except Exception as e:
                        st.error(f"Error: {e}")
