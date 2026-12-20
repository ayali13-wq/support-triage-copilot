"""Temporal workflow for support triage with human-in-the-loop approval."""
import asyncio
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Optional

from temporalio import workflow, activity

# Ensure triage/ is on sys.path for activity imports
_triage_dir = str(Path(__file__).resolve().parent)
if _triage_dir not in sys.path:
    sys.path.insert(0, _triage_dir)

MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")


def _setting(name):
    """Required setting for an activity; a clear error (shown in the worker log) if it is missing."""
    import settings
    return settings.require(name)

RAG_SYSTEM_PROMPT = """You are a support triage assistant for a software company.
You will receive a customer ticket, relevant support document sections, and optionally account information.

Return ONLY a JSON object with these keys:
- status: one of "recommend" (you can give a next step), "needs_info" (a specific detail is missing), "escalate" (needs investigation)
- summary: one or two sentences describing the issue
- evidence_ids: list of section IDs from the provided documents that support your answer (e.g. ["EXP-01#format-entitlement"]). Only cite IDs that appear in the provided sections.
- next_action: what the support engineer should do or share (required for recommend and escalate)
- question: the specific question to ask the customer (required for needs_info)

Rules:
- Only cite section IDs that were provided to you. Do not invent IDs.
- If the provided sections do not contain enough information, set status to "needs_info" or "escalate" as appropriate.
- If account lookup failed or the account was not found, ask for clarification.
- IMPORTANT: If you need to ask the customer a question before you can diagnose the issue (e.g. missing details like identity provider, error message, account ID), set status to "needs_info" and put the question in the "question" field. Do NOT use "recommend" with a next_action that asks the customer a question.
- If a policy section says to prepare a support follow-up (a follow-up ticket for support), set status to "escalate".
- Use the CURRENT policy. Ignore archived documents.
Output JSON only, no extra text."""


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class TriageInput:
    case_id: str
    ticket: str
    # Set when the engineer escalates a ticket the model did not escalate. The draft still
    # waits for an operator's approve Signal like any other escalation.
    manual_reason: str = ""


@dataclass
class ApprovalSignal:
    approved: bool
    reviewer: str = ""
    note: str = ""


@dataclass
class AgentQuestion:
    question: str
    request_id: str = ""


# ---------------------------------------------------------------------------
# Activities (run outside the workflow sandbox — can import anything)
# ---------------------------------------------------------------------------

@activity.defn
async def activity_lookup_account(account_id: str) -> dict:
    # Read-only lookup through the MCP server. Timeouts and unknown IDs come back as
    # outcomes (not exceptions), so the workflow carries on and the model is told why.
    from mcp_client import lookup_account_mcp
    result = await lookup_account_mcp(account_id)
    return {"outcome": result["outcome"], "context": result["context"]}


@activity.defn
async def activity_retrieve_sections(query: str) -> list:
    from rag import embed_texts
    from supabase import create_client
    q_vec = embed_texts([query])[0]
    sb = create_client(_setting("SUPABASE_URL"), _setting("SUPABASE_KEY"))
    result = sb.rpc("match_sections", {
        "query_embedding": q_vec,
        "match_count": 3,
        "filter_status": "current",
    }).execute()
    return [
        {"id": r["id"], "doc_id": r["doc_id"], "status": r["status"],
         "title": r["title"], "text": r["body"]}
        for r in result.data
    ]


@activity.defn
async def activity_call_model(ticket: str, context_text: str) -> str:
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=_setting("GEMINI_API_KEY"))
    user_message = f"Ticket:\n{ticket}\n\n---\nRelevant support documents:\n{context_text}"
    resp = client.models.generate_content(
        model=MODEL,
        contents=user_message,
        config=types.GenerateContentConfig(
            system_instruction=RAG_SYSTEM_PROMPT,
            response_mime_type="application/json",
            temperature=0,
        ),
    )
    return resp.text or ""


@activity.defn
async def activity_validate_result(raw: str) -> dict:
    from schema import validate, parse_json, ValidationError
    try:
        result = validate(parse_json(raw))
        return {"ok": True, "result": result}
    except ValidationError as e:
        return {"ok": False, "error": str(e)}


@activity.defn
async def activity_save_ticket(case_id: str, triage_result_json: str, ticket_text: str, approved: bool, reviewer: str) -> dict:
    from tracker import make_draft, save_ticket, reject_draft
    triage_result = json.loads(triage_result_json)
    draft = make_draft(case_id, triage_result, ticket_text)
    if approved:
        # Supabase first; if it cannot be used, the JSON file, with a warning for the UI.
        result = save_ticket(draft)
        # Demo hook: fail the first attempt AFTER the write. Temporal retries the activity,
        # and the stable draft_id makes the retry a no-op, so the tracker still holds one ticket.
        if os.environ.get("SIMULATE_SAVE_FAILURE") == "1" and activity.info().attempt == 1:
            raise RuntimeError("Simulated failure after tracker write (attempt 1)")
        return {"action": "approved", **result}
    msg = reject_draft(draft)
    return {"action": "rejected", "saved": False, "backend": None, "message": msg, "warning": None}


@activity.defn
async def activity_answer_question(question: str) -> dict:
    from rag import embed_texts
    from supabase import create_client
    q_vec = embed_texts([question])[0]
    sb = create_client(_setting("SUPABASE_URL"), _setting("SUPABASE_KEY"))
    result = sb.rpc("match_sections", {
        "query_embedding": q_vec,
        "match_count": 3,
        "filter_status": "current",
    }).execute()

    sections = [{"id": r["id"], "title": r["title"], "text": r["body"]} for r in result.data]
    evidence_ids = [s["id"] for s in sections]
    parts = [f"[{s['id']}] {s['title']}\n{s['text']}" for s in sections]
    context = "\n\n---\n\n".join(parts)

    from google import genai
    from google.genai import types
    client = genai.Client(api_key=_setting("GEMINI_API_KEY"))
    resp = client.models.generate_content(
        model=MODEL,
        contents=f"Question: {question}\n\nRelevant documents:\n{context}",
        config=types.GenerateContentConfig(
            system_instruction="You are a support assistant. Answer the question using ONLY the provided documents. Be concise. Cite section IDs in brackets like [EXP-01#format-entitlement]. IMPORTANT: You MUST answer in the EXACT same language the user wrote their question in. If the question is in English, answer in English. If in Hebrew, answer in Hebrew. Never switch languages.",
            temperature=0,
        ),
    )
    return {"answer": resp.text or "", "evidence_ids": evidence_ids}


# ---------------------------------------------------------------------------
# Workflow (deterministic — no I/O, no imports beyond temporalio)
# ---------------------------------------------------------------------------

@workflow.defn(sandboxed=False)
class TriageWorkflow:
    def __init__(self):
        self.logs: list[dict] = []
        self.approval_signal: Optional[ApprovalSignal] = None
        self.result: Optional[dict] = None
        self.agent_answers: list[dict] = []
        self.status = "started"
        self.input: Optional[TriageInput] = None

    def _log(self, step: str, status: str, detail: str = ""):
        self.logs.append({"step": step, "status": status, "detail": detail})

    @workflow.run
    async def run(self, input: TriageInput) -> dict:
        self.input = input
        self.status = "processing"
        self._log("start", "ok", f"Case {input.case_id} received")

        # 1. Account lookup
        match = re.search(r"\b(A\d{3,})\b", input.ticket)
        account_id = match.group(1) if match else None
        account_context = ""
        account_outcome = None

        if account_id:
            self._log("account_lookup", "running", f"Looking up {account_id}")
            acct_result = await workflow.execute_activity(
                activity_lookup_account,
                account_id,
                start_to_close_timeout=timedelta(seconds=30),
            )
            account_context = f"\n\nAccount information:\n{acct_result['context']}"
            account_outcome = acct_result["outcome"]
            self._log("account_lookup", acct_result["outcome"], acct_result["context"])
        else:
            self._log("account_lookup", "skipped", "No account ID in ticket")

        # 2. RAG retrieval from Supabase
        self._log("retrieval", "running", "Searching knowledge base")
        sections = await workflow.execute_activity(
            activity_retrieve_sections,
            input.ticket,
            start_to_close_timeout=timedelta(seconds=60),
        )
        retrieved_ids = [s["id"] for s in sections]
        parts = [f"[{s['id']}] {s['title']}\n{s['text']}" for s in sections]
        context_text = "\n\n---\n\n".join(parts) + account_context
        self._log("retrieval", "ok", f"Retrieved {len(sections)} sections: {', '.join(retrieved_ids)}")

        # 3. Model call
        self._log("model_call", "running", "Calling Gemini")
        raw = await workflow.execute_activity(
            activity_call_model,
            args=[input.ticket, context_text],
            start_to_close_timeout=timedelta(seconds=60),
        )

        # 4. Validate result (in activity to avoid sandbox issues)
        validated = await workflow.execute_activity(
            activity_validate_result,
            raw,
            start_to_close_timeout=timedelta(seconds=10),
        )

        if not validated["ok"]:
            self._log("model_call", "error", validated["error"])
            self.result = {"status": "escalate", "summary": "Model output invalid", "error": validated["error"]}
            self.status = "failed"
            return self.result

        triage_result = validated["result"]
        cited = triage_result.get("evidence_ids", [])
        triage_result["evidence_ids"] = [eid for eid in cited if eid in retrieved_ids]
        triage_result["_retrieved_ids"] = sorted(retrieved_ids)
        if account_id:  # the draft's account ID comes from here (see tracker.make_draft)
            triage_result["_account_lookup"] = {"account_id": account_id, "outcome": account_outcome}
        self._log("model_call", "ok", f"Status: {triage_result['status']}")

        # 4b. Manual escalation requested by the engineer: keep the model's summary and
        # evidence, record what it originally said, and route the draft to approval.
        reason = input.manual_reason.strip()
        if reason and triage_result["status"] != "escalate":
            triage_result["_model_status"] = triage_result["status"]
            triage_result["_manual_escalation"] = True
            triage_result["status"] = "escalate"
            triage_result["next_action"] = f"Manual escalation by the support engineer: {reason}"
            triage_result["question"] = None
            self._log("manual_escalation", "ok",
                      f"Model said {triage_result['_model_status']}; escalated by the engineer: {reason}")
        self.result = triage_result

        # 5. If escalate → wait for human approval signal
        if triage_result["status"] == "escalate":
            self.status = "waiting_approval"
            self._log("approval", "waiting", "Escalation requires human approval")

            await workflow.wait_condition(lambda: self.approval_signal is not None)

            save_result = await workflow.execute_activity(
                activity_save_ticket,
                args=[input.case_id, json.dumps(triage_result), input.ticket,
                      self.approval_signal.approved, self.approval_signal.reviewer],
                start_to_close_timeout=timedelta(seconds=10),
            )

            if self.approval_signal.approved:
                self._log("approval", "approved", f"By {self.approval_signal.reviewer}: {self.approval_signal.note}")
                if save_result.get("warning"):
                    self._log("tracker", "fallback", save_result["warning"])
                else:
                    self._log("tracker", "ok", save_result["message"])
                triage_result["_approval"] = "approved"
                triage_result["_storage"] = save_result.get("backend")
                triage_result["_storage_warning"] = save_result.get("warning")
            else:
                self._log("approval", "rejected", f"By {self.approval_signal.reviewer}: {self.approval_signal.note}")
                self._log("tracker", "ok", save_result["message"])
                triage_result["_approval"] = "rejected"
        else:
            self._log("approval", "skipped", f"Status is {triage_result['status']}, no approval needed")

        self.status = "completed"
        self._log("done", "ok", f"Final status: {triage_result['status']}")
        return triage_result

    @workflow.signal
    async def approve(self, signal: ApprovalSignal):
        self.approval_signal = signal

    @workflow.signal
    async def ask_agent(self, question: AgentQuestion):
        result = await workflow.execute_activity(
            activity_answer_question,
            question.question,
            start_to_close_timeout=timedelta(seconds=60),
        )
        self.agent_answers.append({
            "answer": result["answer"],
            "evidence_ids": result["evidence_ids"],
            "request_id": question.request_id,
        })

    @workflow.query
    def get_logs(self) -> list:
        return self.logs

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.query
    def get_result(self) -> Optional[dict]:
        return self.result

    @workflow.query
    def get_agent_answers(self) -> list:
        return self.agent_answers

    @workflow.query
    def get_draft(self) -> Optional[dict]:
        """The escalation draft the operator is asked to approve (same draft_id that gets saved)."""
        if self.input is None or not self.result or self.result.get("status") != "escalate":
            return None
        from tracker import make_draft
        return make_draft(self.input.case_id, self.result, self.input.ticket)


@workflow.defn(sandboxed=False)
class AgentWorkflow:
    """Answers one free-form question. Runs on the worker, which holds the API keys."""

    @workflow.run
    async def run(self, question: str) -> dict:
        return await workflow.execute_activity(
            activity_answer_question,
            question,
            start_to_close_timeout=timedelta(seconds=60),
        )
