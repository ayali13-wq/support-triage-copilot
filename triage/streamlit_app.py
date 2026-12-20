"""Streamlit UI: submit a ticket, follow its workflow, approve or reject the draft, ask the agent.

Model and search calls run on the worker. This UI talks to Temporal and reads the ticket
count: from Supabase when SUPABASE_URL / SUPABASE_KEY are set, else from the local JSON file.
Theme: .streamlit/config.toml (run from the project root).
"""
import asyncio
import json
import os
import sys
import uuid
from pathlib import Path

import streamlit as st
from temporalio.client import Client

sys.path.insert(0, str(Path(__file__).resolve().parent))

from workflows import TriageInput, ApprovalSignal, TriageWorkflow, AgentWorkflow  # noqa: E402
from tracker import storage_status, default_case_id  # noqa: E402

TASK_QUEUE = "triage-queue"
DATA = Path(__file__).resolve().parent.parent / "data"

# Triage status -> (badge color, icon, label). Text always accompanies the color.
STATUS_STYLE = {
    "recommend": ("green", ":material/check_circle:", "Recommend"),
    "needs_info": ("orange", ":material/help:", "Needs info"),
    "escalate": ("red", ":material/priority_high:", "Escalate"),
}
# Workflow state -> (badge color, icon, label)
RUN_STYLE = {
    "started": ("blue", ":material/schedule:", "Started"),
    "processing": ("blue", ":material/progress_activity:", "Processing"),
    "waiting_approval": ("orange", ":material/front_hand:", "Waiting for approval"),
    "completed": ("green", ":material/check_circle:", "Completed"),
    "failed": ("red", ":material/error:", "Failed"),
}
STEP_ICONS = {
    "ok": ":material/check_circle:", "found": ":material/check_circle:",
    "approved": ":material/check_circle:", "running": ":material/progress_activity:",
    "waiting": ":material/front_hand:", "skipped": ":material/skip_next:",
    "not_found": ":material/warning:", "timeout": ":material/timer_off:",
    "error": ":material/error:", "rejected": ":material/cancel:",
    "fallback": ":material/warning:",
}
STEP_NAMES = {
    "start": "Ticket received", "account_lookup": "Account lookup (MCP)",
    "retrieval": "Document search (RAG)", "model_call": "Model + validation",
    "manual_escalation": "Manual escalation",
    "approval": "Operator approval", "tracker": "Ticket tracker", "done": "Done",
}

HERO_IMAGE = Path(__file__).resolve().parent / "assets" / "agent.svg"


def workspace_css():
    """A calm workspace: tinted header band and white, softly shadowed cards (the user asked
    for a nicer background). Scoped to the .st-key-* classes of keyed containers only."""
    dark = st.context.theme.type == "dark"
    tint_a, tint_b, dots, edge, card, shadow = (
        ("rgba(37,99,235,0.28)", "rgba(124,58,237,0.20)", "rgba(147,197,253,0.10)",
         "rgba(96,165,250,0.25)", "#131C31", "0 8px 24px rgba(0,0,0,0.35)")
        if dark else
        ("rgba(191,219,254,0.95)", "rgba(221,214,254,0.85)", "rgba(29,78,216,0.08)",
         "rgba(29,78,216,0.14)", "#FFFFFF", "0 1px 2px rgba(15,23,42,0.04), 0 8px 24px rgba(15,23,42,0.07)")
    )
    st.html(f"""<style>
    .st-key-hero {{
        background:
            radial-gradient(circle, {dots} 1.2px, transparent 1.3px) 0 0 / 18px 18px,
            radial-gradient(110% 120% at 0% 0%, {tint_a} 0%, transparent 62%),
            radial-gradient(110% 120% at 100% 100%, {tint_b} 0%, transparent 62%);
        border: 1px solid {edge};
        border-radius: 1.25rem;
        padding: 1.25rem 1.75rem;
    }}
    [class*="st-key-card_"] {{
        background: {card};
        border-radius: 0.9rem;
        box-shadow: {shadow};
    }}
    </style>""")


# ---------------------------------------------------------------------------
# Temporal helpers
# ---------------------------------------------------------------------------

async def get_client():
    return await Client.connect(os.environ.get("TEMPORAL_ADDRESS", "localhost:7233"))


def run_async(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


async def find_pending():
    """Every triage workflow waiting for an operator decision, newest first."""
    client = await get_client()
    pending = []
    query = 'WorkflowType="TriageWorkflow" AND ExecutionStatus="Running"'
    async for wf in client.list_workflows(query):
        handle = client.get_workflow_handle(wf.id, run_id=wf.run_id)
        try:
            if await handle.query(TriageWorkflow.get_status) != "waiting_approval":
                continue
        except Exception:
            continue  # worker offline or workflow not queryable right now
        try:
            draft = await handle.query(TriageWorkflow.get_draft)
        except Exception:
            draft = None  # e.g. a worker still running older code
        pending.append({"workflow_id": wf.id, "started": wf.start_time, "draft": draft})
    return sorted(pending, key=lambda p: p["started"], reverse=True)


async def query_draft(workflow_id):
    client = await get_client()
    return await client.get_workflow_handle(workflow_id).query(TriageWorkflow.get_draft)


async def query_run(workflow_id):
    client = await get_client()
    handle = client.get_workflow_handle(workflow_id)
    return (await handle.query(TriageWorkflow.get_logs),
            await handle.query(TriageWorkflow.get_status),
            await handle.query(TriageWorkflow.get_result))


async def start_run(case_id, ticket, manual_reason=""):
    client = await get_client()
    wf_id = f"triage-{case_id}-{uuid.uuid4().hex[:6]}"
    await client.start_workflow(TriageWorkflow.run,
                                TriageInput(case_id=case_id, ticket=ticket, manual_reason=manual_reason),
                                id=wf_id, task_queue=TASK_QUEUE)
    return wf_id


async def send_decision(workflow_id, approved, reviewer, note):
    client = await get_client()
    await client.get_workflow_handle(workflow_id).signal(
        TriageWorkflow.approve, ApprovalSignal(approved=approved, reviewer=reviewer, note=note))


async def ask_agent(question):
    client = await get_client()
    return await client.execute_workflow(AgentWorkflow.run, question,
                                         id=f"agent-{uuid.uuid4().hex[:8]}", task_queue=TASK_QUEUE)


@st.cache_data
def load_cases():
    with open(DATA / "eval" / "development-cases.json", encoding="utf-8") as f:
        return json.load(f)


# The Temporal Web UI as the engineer's browser reaches it (not the container-internal address).
TEMPORAL_UI_URL = os.environ.get("TEMPORAL_UI_URL", "http://localhost:8233").rstrip("/")


def decision_block(workflow_id, draft, rerun_scope="app"):
    """Draft details (collapsed) plus the Approve / Reject form for one waiting workflow."""
    if draft:
        with st.expander("Draft details", icon=":material/description:"):
            st.markdown("  \n".join([
                f"**Title:** {draft['title']}",
                f"**Reason:** {draft['reason']}",
                f"**Account ID:** {draft['account_id'] or 'unknown'}",
                f"**Draft ID:** {draft['draft_id']}",
            ]))
            st.markdown("**Customer ticket**")
            st.write(draft["ticket_text"])
            st.caption("The draft ID is the idempotency key: approving the same draft again "
                       "does not create a second ticket.")
    else:
        st.warning("Draft details are not available. Restart the worker so it runs the latest code.")

    with st.form(f"decision_{workflow_id}", border=False):
        with st.container(horizontal=True, vertical_alignment="bottom"):
            reviewer = st.text_input("Reviewer", placeholder="Your name")
            note = st.text_input("Note (optional)")
        with st.container(horizontal=True):
            approve = st.form_submit_button("Approve", type="primary", icon=":material/check:")
            reject = st.form_submit_button("Reject", icon=":material/close:")
    if approve or reject:
        try:
            run_async(send_decision(workflow_id, bool(approve), reviewer, note))
            st.session_state.flash = ("ok", f"{'Approved' if approve else 'Rejected'} `{workflow_id}`.")
        except Exception as e:
            st.session_state.flash = ("err", f"Could not send the decision: {e}")
        st.rerun(scope=rerun_scope)


def plain_outcome(result, run_status):
    """One plain sentence on what the operator should do with this result."""
    kind, approval = result.get("status"), result.get("_approval")
    if kind == "recommend":
        return "You can answer the customer now."
    if kind == "needs_info":
        return "Ask the customer for the missing details first."
    if approval == "approved":
        if result.get("_storage") == "json":
            return "Approved: the ticket is saved in the local JSON file."
        return "Approved: the ticket is saved in the database."
    if approval == "rejected":
        return "Rejected: no ticket was saved."
    if run_status == "waiting_approval":
        return "Needs investigation: approve or reject the draft here."
    return "Needs investigation."


def temporal_link(workflow_id):
    """Button that opens this run's Event History in the Temporal Web UI, in a new tab."""
    st.link_button("Open in Temporal", f"{TEMPORAL_UI_URL}/namespaces/default/workflows/{workflow_id}",
                   icon=":material/open_in_new:", type="tertiary")


def badge(style_map, key):
    color, icon, label = style_map.get(key, ("gray", ":material/circle:", str(key)))
    st.badge(label, icon=icon, color=color)


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------

st.set_page_config(page_title="Support triage copilot", page_icon=":material/support_agent:",
                   layout="wide")

if "workflow_id" not in st.session_state:
    st.session_state.workflow_id = None
if "last_run_status" not in st.session_state:
    st.session_state.last_run_status = None
if "chat_history" not in st.session_state:
    st.session_state.chat_history = []
if "flash" not in st.session_state:
    st.session_state.flash = None
if "run_inputs" not in st.session_state:
    st.session_state.run_inputs = {}  # workflow ID -> (case ID, ticket text), for manual escalation

cases = load_cases()
case_map = {c["id"]: c for c in cases}

workspace_css()
with st.container(key="hero", horizontal=True, vertical_alignment="center", gap="large"):
    st.image(str(HERO_IMAGE), width=110, alt="")  # decorative: the title says what it is
    with st.container(gap="small"):
        st.title("Support triage copilot", anchor=False)
        st.caption("Paste a customer ticket. The copilot checks the account, finds the policy "
                   "and suggests the next step. Escalations wait for your approval.")

try:
    pending = run_async(find_pending())
    temporal_ok = True
except Exception:
    pending, temporal_ok = [], False

with st.grid(3):
    with st.container(key="card_stat_tickets", border=True, height="stretch"):
        storage, ticket_count, storage_reason = storage_status()
        st.metric("Tickets in tracker", ticket_count, icon=":material/inventory_2:")
        if storage == "supabase":
            st.caption(":material/cloud_done: Saved in the Supabase database")
        else:
            st.caption(":material/save: Saved in local JSON (database unavailable)",
                       help=f"Tickets go to tracker_data/tickets.json because the database "
                            f"could not be used: {storage_reason}")
    with st.container(key="card_stat_drafts", border=True, height="stretch"):
        st.metric("Drafts waiting for approval", len(pending), icon=":material/front_hand:")
        if any(p["workflow_id"] != st.session_state.workflow_id for p in pending):
            st.markdown("[:material/arrow_downward: Review other drafts](#waiting-for-approval)")
    with st.container(key="card_stat_temporal", border=True, height="stretch"):
        st.metric("Temporal", "Connected" if temporal_ok else "Offline",
                  icon=":material/hub:" if temporal_ok else ":material/cloud_off:")

if not temporal_ok:
    st.error("Start the Temporal server (Docker) and the worker, then reload this page.",
             title="Cannot reach Temporal", icon=":material/cloud_off:")

if st.session_state.flash:
    kind, text = st.session_state.flash
    (st.success if kind == "ok" else st.error)(text)
    st.session_state.flash = None

tab_triage, tab_agent = st.tabs([":material/assignment: Triage", ":material/forum: Ask the agent"])

# ===========================================================================
# Triage: new ticket | current run, then the approval queue
# ===========================================================================

with tab_triage:
    col_new, col_run = st.columns([2, 3], gap="medium")

    with col_new:
        with st.container(key="card_new", border=True):
            st.subheader("New ticket", icon=":material/edit_note:")
            options = ["Custom ticket"] + [c["id"] for c in cases]
            selected = st.selectbox(
                "Sample case", options,
                format_func=lambda o: o if o == "Custom ticket" else f"{o} · {case_map[o]['ticket'][:48]}…",
            )
            sample = case_map.get(selected)
            case_id = st.text_input("Case ID (optional)", value=sample["id"] if sample else "",
                                    key=f"case_id_{selected}",
                                    placeholder="Leave empty to generate one from the ticket text",
                                    help="An empty ID becomes T-xxxxxx, derived from the ticket text, "
                                         "so rerunning the same ticket keeps the same draft ID.")
            ticket_text = st.text_area("Ticket text", value=sample["ticket"] if sample else "",
                                       height=140, key=f"ticket_{selected}")
            if st.button("Start triage", type="primary", icon=":material/play_arrow:",
                         width="stretch", disabled=not (ticket_text.strip() and temporal_ok)):
                try:
                    run_case_id = case_id.strip() or default_case_id(ticket_text)
                    st.session_state.workflow_id = run_async(start_run(run_case_id, ticket_text))
                    st.session_state.run_inputs[st.session_state.workflow_id] = (run_case_id, ticket_text)
                    st.session_state.last_run_status = None
                except Exception as e:
                    st.error(f"Failed to start the workflow: {e}")

    with col_run:
        # A number, not "2s": a time string makes Streamlit import numpy/pandas, which this
        # machine's Application Control policy can block.
        @st.fragment(run_every=2)
        def current_run():
            with st.container(key="card_run", border=True):
                st.subheader("Current run", icon=":material/account_tree:")
                wf_id = st.session_state.workflow_id
                if not wf_id:
                    st.caption("Start a ticket to follow its workflow here.")
                    return
                try:
                    logs, status, result = run_async(query_run(wf_id))
                except Exception as e:
                    st.warning(f"Cannot query `{wf_id}`: {e}")
                    return

                with st.container(horizontal=True, vertical_alignment="center"):
                    badge(RUN_STYLE, status)
                    st.caption(f"`{wf_id}`")
                    temporal_link(wf_id)

                # One line per step, showing its latest state ("running" is replaced by the result).
                latest = {}
                for log in logs:
                    latest[log["step"]] = log

                def step_line(log):
                    icon = STEP_ICONS.get(log["status"], ":material/info:")
                    detail = log["detail"].rstrip(" :")  # "By Dana:" when no note was given
                    return f"{icon} **{STEP_NAMES.get(log['step'], log['step'])}** · {detail}"

                has_result = bool(result and result.get("status") in STATUS_STYLE)
                if not has_result and latest:
                    # Still working: show only the step in progress, the rest is in the list below.
                    st.markdown(step_line(list(latest.values())[-1]))

                if has_result:
                    with st.container(border=True):
                        with st.container(horizontal=True, vertical_alignment="center"):
                            badge(STATUS_STYLE, result["status"])
                            st.markdown(f"**{plain_outcome(result, status)}**")
                        st.markdown(result.get("summary", ""))
                        if result.get("question"):
                            st.markdown(f"**Question for the customer:** {result['question']}")
                        elif result.get("next_action"):
                            st.markdown(f"**Next action:** {result['next_action']}")
                        if result.get("evidence_ids"):
                            st.markdown(" ".join(f":blue-badge[{e}]" for e in result["evidence_ids"]))
                    if result.get("_storage_warning"):
                        st.warning(result["_storage_warning"], icon=":material/save:")

                # Decide here, next to the result, instead of scrolling to the queue.
                if status == "waiting_approval":
                    current_draft = next((p["draft"] for p in pending if p["workflow_id"] == wf_id), None)
                    if current_draft is None:
                        try:
                            current_draft = run_async(query_draft(wf_id))
                        except Exception:
                            current_draft = None
                    decision_block(wf_id, current_draft)

                # The full step log, collapsed: Temporal keeps every event for deeper digging.
                if latest:
                    with st.expander(f"Workflow steps ({len(latest)})", icon=":material/list:"):
                        for log in latest.values():
                            st.markdown(step_line(log))

                if has_result:
                    # The engineer can still escalate a ticket the model answered. This starts a new
                    # run whose draft waits for Approve like any other: no ticket is saved here.
                    run_input = st.session_state.run_inputs.get(wf_id)
                    if (status == "completed" and run_input
                            and result.get("status") in ("recommend", "needs_info")):
                        with st.popover("Escalate manually", icon=":material/outgoing_mail:"):
                            with st.form(f"manual_{wf_id}", border=False):
                                reason = st.text_input("Why does this need investigation?",
                                                       placeholder="e.g. Customer says the CSV alternative does not work")
                                if st.form_submit_button("Create draft for approval", type="primary",
                                                         icon=":material/front_hand:"):
                                    if not reason.strip():
                                        st.warning("Add a reason so the draft explains the escalation.")
                                    else:
                                        new_id = run_async(start_run(*run_input, manual_reason=reason.strip()))
                                        st.session_state.run_inputs[new_id] = run_input
                                        st.session_state.workflow_id = new_id
                                        st.session_state.last_run_status = None
                                        st.rerun(scope="app")
                    with st.expander("Raw result", icon=":material/data_object:"):
                        st.json(result)

            # A run that changes state (e.g. now waiting for approval) refreshes the whole
            # page, so the approval queue and the counters below pick it up.
            if status != st.session_state.last_run_status:
                first_look = st.session_state.last_run_status is None
                st.session_state.last_run_status = status
                if not first_look and status in ("waiting_approval", "completed", "failed"):
                    st.rerun(scope="app")

        current_run()

    # --------------------------------------------------------------------- #
    # Drafts from other runs (another tab, before a reload). The current run's draft is
    # decided in the Current run card above, so it is not repeated here.
    others = [p for p in pending if p["workflow_id"] != st.session_state.workflow_id]
    st.subheader("Other drafts waiting for approval", icon=":material/front_hand:",
                 anchor="waiting-for-approval")
    if not others:
        st.caption("No other escalation drafts are waiting. Drafts from any run appear here, "
                   "even after a page reload or a worker restart.")
    else:
        ids = [p["workflow_id"] for p in others]
        chosen_id = st.selectbox(
            "Draft", ids,
            format_func=lambda i: f"{i}  ·  started {next(p['started'] for p in others if p['workflow_id'] == i):%H:%M:%S}",
        )
        draft = next(p["draft"] for p in others if p["workflow_id"] == chosen_id)
        with st.container(key="card_draft", border=True):
            if draft:
                st.markdown(f"**{draft['title'].strip()}**")
                st.markdown(draft["summary"])
                if draft["evidence_ids"]:
                    st.markdown(" ".join(f":blue-badge[{e}]" for e in draft["evidence_ids"]))
            temporal_link(chosen_id)
            decision_block(chosen_id, draft)

# ===========================================================================
# Agent chat (runs on the worker as a short workflow)
# ===========================================================================

AGENT_AVATAR = ":material/smart_toy:"
AGENT_GREETING = "Hi! Ask me about plans, exports, billing or sign-in. I answer from the knowledge base."
SUGGESTIONS = {
    ":blue[:material/schedule:] Scheduled exports": "Which plans include scheduled exports?",
    ":violet[:material/receipt_long:] Invoices": "Can a workspace member download invoices?",
    ":green[:material/upload_file:] Import error": "What does error IMPORT_101 mean when I upload a CSV?",
    ":orange[:material/login:] Login loop": "A user is stuck in a login loop with SSO. What should we ask?",
}


def agent_panel_css():
    """Background for the agent panel and a stand-out input box (the user asked for this styling).

    Scoped to the .st-key-* classes of keyed elements, not to Streamlit's private class names.
    """
    dark = st.context.theme.type == "dark"
    tint_a, tint_b, dots, edge, box, accent = (
        ("rgba(37,99,235,0.22)", "rgba(124,58,237,0.16)", "rgba(147,197,253,0.10)",
         "rgba(96,165,250,0.25)", "rgba(15,23,42,0.75)", "#60A5FA")
        if dark else
        ("rgba(219,234,254,0.95)", "rgba(237,233,254,0.85)", "rgba(29,78,216,0.07)",
         "rgba(29,78,216,0.14)", "rgba(255,255,255,0.88)", "#1D4ED8")
    )
    st.html(f"""<style>
    .st-key-agent_panel {{
        background:
            radial-gradient(circle, {dots} 1.2px, transparent 1.3px) 0 0 / 18px 18px,
            radial-gradient(120% 90% at 0% 0%, {tint_a} 0%, transparent 60%),
            radial-gradient(120% 90% at 100% 100%, {tint_b} 0%, transparent 60%);
        border: 1px solid {edge};
        border-radius: 1.25rem;
        padding: 1.5rem;
    }}
    .st-key-agent_chat {{
        background: {box};
        border: 1px solid {edge};
        border-radius: 1rem;
        padding: 0.75rem 1rem;
    }}
    .st-key-agent_input {{
        border: 2px solid {accent};
        border-radius: 0.9rem;
        box-shadow: 0 6px 18px rgba(29, 78, 216, 0.18);
    }}
    </style>""")


def show_message(msg):
    with st.chat_message(msg["role"], avatar=AGENT_AVATAR if msg["role"] == "assistant" else None):
        st.markdown(msg["content"])
        if msg.get("evidence_ids"):
            st.markdown(" ".join(f":blue-badge[{e}]" for e in msg["evidence_ids"]))


with tab_agent:
    agent_panel_css()
    with st.container(key="agent_panel", gap="medium"):
        # The conversation: the agent greets first, then questions and answers. New messages are
        # written into this box, which sits above the input, so they never appear below it.
        # Before the first question it only holds the short greeting, so the input sits right
        # under it; once there is a conversation it gets a fixed, scrollable height.
        conversation = st.container(key="agent_chat", gap="small",
                                    height=360 if st.session_state.chat_history else "content")
        with conversation:
            show_message({"role": "assistant", "content": AGENT_GREETING})
            for msg in st.session_state.chat_history:
                show_message(msg)

        # Default submit mode: "disable" never re-enabled here, because the Triage tab's
        # auto-refreshing fragment keeps a run in progress.
        prompt = st.chat_input("Type a question for the agent and press Enter", key="agent_input")

        if not st.session_state.chat_history:
            suggestions = st.empty()
            picked = suggestions.pills("Or try one of these", list(SUGGESTIONS), key="agent_suggestion")
            if picked and not prompt:
                prompt = SUGGESTIONS[picked]
            if prompt:
                suggestions.empty()

        if prompt:
            st.session_state.chat_history.append({"role": "user", "content": prompt})
            with conversation:
                show_message({"role": "user", "content": prompt})
                with st.chat_message("assistant", avatar=AGENT_AVATAR):
                    with st.spinner("Searching the knowledge base…"):
                        try:
                            result = run_async(ask_agent(prompt))
                            st.markdown(result["answer"])
                            if result["evidence_ids"]:
                                st.markdown(" ".join(f":blue-badge[{e}]" for e in result["evidence_ids"]))
                            st.session_state.chat_history.append({
                                "role": "assistant", "content": result["answer"],
                                "evidence_ids": result["evidence_ids"],
                            })
                        except Exception as e:
                            st.error(f"The agent could not answer: {e}", icon=":material/error:")
