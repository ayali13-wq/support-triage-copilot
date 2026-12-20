"""Full triage: ticket -> account lookup -> retrieve sections -> model -> validated result."""
import argparse
import json
import os
import sys
from pathlib import Path

from schema import ValidationError, validate, parse_json
from rag import load_sections, build_index, retrieve, format_context, upsert_sections
from mcp_client import account_context_for, extract_account_id  # noqa: F401 (re-exported)
import settings

MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
DATA = Path(__file__).resolve().parent.parent / "data"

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
- If a policy section says to prepare a support follow-up (a follow-up ticket for support), set status to "escalate".
{needs_info_rule}- Use the CURRENT policy. Ignore archived documents.
Output JSON only, no extra text."""

# The one change made after diagnosing the D5 failure (see ENGINEERING_NOTE.md).
# `--before-fix` in eval/run_eval.py drops it to reproduce the "before" run.
D5_FIX_RULE = """- IMPORTANT: If you need to ask the customer a question before you can diagnose the issue (e.g. missing details like identity provider, error message, account ID), set status to "needs_info" and put the question in the "question" field. Do NOT use "recommend" with a next_action that asks the customer a question.
"""


def rag_system_prompt(with_d5_fix=True):
    return RAG_SYSTEM_PROMPT.replace("{needs_info_rule}", D5_FIX_RULE if with_d5_fix else "")


# ---------------------------------------------------------------------------
# Model call
# ---------------------------------------------------------------------------

def call_model_with_context(ticket, context_text, system_prompt=None):
    """Send the ticket + retrieved sections + account info to Gemini."""
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=settings.require("GEMINI_API_KEY"))
    user_message = f"Ticket:\n{ticket}\n\n---\nRelevant support documents:\n{context_text}"
    resp = client.models.generate_content(
        model=MODEL,
        contents=user_message,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt or rag_system_prompt(),
            response_mime_type="application/json",
            temperature=0,
        ),
    )
    return resp.text or ""


# ---------------------------------------------------------------------------
# Citation filtering
# ---------------------------------------------------------------------------

def filter_citations(result, retrieved_ids):
    """Remove any evidence_ids that were not in the retrieved sections."""
    cited = result.get("evidence_ids", [])
    valid = [eid for eid in cited if eid in retrieved_ids]
    removed = [eid for eid in cited if eid not in retrieved_ids]
    result["evidence_ids"] = valid
    return removed


# ---------------------------------------------------------------------------
# Main triage flow
# ---------------------------------------------------------------------------

def triage_rag(ticket, caller=None, retries=1, query_vec=None, account=None, with_d5_fix=True):
    """Full triage: account lookup (MCP) -> retrieve from Supabase -> model -> validate -> filter.

    account: a result of mcp_client.account_context_for(ticket). The evaluation runner
             passes the same one to the baseline and to RAG; when omitted it is looked up here.
    query_vec: pass to skip the embedding API call during testing.
    with_d5_fix: False reproduces the prompt from before the D5 fix.
    """
    # 1. Account lookup through the MCP server (found / not_found / timeout / error)
    if account is None:
        account = account_context_for(ticket)
    account_id, account_outcome = account["account_id"], account["outcome"]
    account_context = f"\n\n{account['context']}" if account["context"] else ""

    # 2. Retrieve relevant sections from Supabase
    retrieved = retrieve(ticket, top_k=3, query_vec=query_vec)
    retrieved_ids = {sec["id"] for sec in retrieved}
    context_text = format_context(retrieved) + account_context

    # 3. Call model
    if caller is None:
        system_prompt = rag_system_prompt(with_d5_fix)
        caller = lambda t, ctx: call_model_with_context(t, ctx, system_prompt)

    last_error = None
    for _ in range(retries + 1):
        try:
            raw = caller(ticket, context_text)
        except Exception as e:
            last_error = f"model call failed: {type(e).__name__}: {str(e)[:300]}"
            continue
        try:
            result = validate(parse_json(raw))
            removed = filter_citations(result, retrieved_ids)
            if removed:
                result["_removed_citations"] = removed
            result["_retrieved_ids"] = sorted(retrieved_ids)
            result["_inputs"] = context_text  # what the model saw besides the ticket (for evaluation)
            if account_id:
                result["_account_lookup"] = {"account_id": account_id, "outcome": account_outcome}
            return result
        except ValidationError as e:
            last_error = str(e)

    return {
        "status": "needs_info",
        "summary": "The model did not return a valid result.",
        "evidence_ids": [],
        "next_action": None,
        "question": "Triage failed; a support engineer should review this ticket manually.",
        "error": last_error,
        "_retrieved_ids": sorted(retrieved_ids),
        "_inputs": context_text,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def load_ticket(case_id, path):
    with open(path, encoding="utf-8") as f:
        for case in json.load(f):
            if case["id"] == case_id:
                return case["ticket"]
    sys.exit(f"case {case_id} not found")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--ticket", help="ticket text")
    p.add_argument("--case", help="case ID, e.g. D4")
    p.add_argument("--cases-file", default=str(DATA / "eval" / "development-cases.json"))
    p.add_argument("--mock", help="raw model output for testing (skips API call)")
    p.add_argument("--before-fix", action="store_true", help="use the prompt from before the D5 fix")
    a = p.parse_args()
    import settings
    settings.check_or_exit()  # also needed with --mock: sections are embedded and uploaded
    ticket = a.ticket or (load_ticket(a.case, a.cases_file) if a.case else sys.exit("give --ticket or --case"))

    # Build index: embed and upload sections to Supabase (once)
    print("Loading knowledge base and uploading to Supabase...", file=sys.stderr)
    sections = load_sections()
    count = build_index(sections)
    print(f"Uploaded {count} sections to Supabase", file=sys.stderr)

    caller = (lambda t, ctx: a.mock) if a.mock is not None else None
    result = triage_rag(ticket, caller=caller, with_d5_fix=not a.before_fix)
    result.pop("_inputs", None)  # long; kept for the evaluation runner only
    print(json.dumps(result, indent=2, ensure_ascii=False))
