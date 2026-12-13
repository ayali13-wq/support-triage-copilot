"""Full triage: ticket -> account lookup -> retrieve sections -> model -> validated result."""
import argparse
import json
import os
import re
import sys
from pathlib import Path

from schema import ValidationError, validate, parse_json
from rag import load_sections, build_index, retrieve, format_context
from mcp_server import (
    lookup_account, format_account_context,
    AccountNotFoundError, AccountTimeoutError,
)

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
- IMPORTANT: If you need to ask the customer a question before you can diagnose the issue (e.g. missing details like identity provider, error message, account ID), set status to "needs_info" and put the question in the "question" field. Do NOT use "recommend" with a next_action that asks the customer a question.
- Use the CURRENT policy. Ignore archived documents.
Output JSON only, no extra text."""


# ---------------------------------------------------------------------------
# Account ID extraction
# ---------------------------------------------------------------------------

def extract_account_id(ticket):
    """Try to find an account ID (like A104, A207) in the ticket text."""
    match = re.search(r"\b(A\d{3,})\b", ticket)
    return match.group(1) if match else None


# ---------------------------------------------------------------------------
# Model call
# ---------------------------------------------------------------------------

def call_model_with_context(ticket, context_text):
    """Send the ticket + retrieved sections + account info to Gemini."""
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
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

def triage_rag(ticket, sections_index, caller=None, retries=1, query_vec=None):
    """Full triage: account lookup -> retrieve -> model -> validate -> filter.

    Pass query_vec to skip the embedding API call during testing.
    """
    # 1. Account lookup (if ticket mentions an account ID)
    account_id = extract_account_id(ticket)
    account_context = ""
    account_outcome = None

    if account_id:
        try:
            account = lookup_account(account_id)
            account_context = f"\n\nAccount information:\n{format_account_context(account)}"
            account_outcome = "found"
        except AccountNotFoundError:
            account_context = f"\n\nAccount lookup: {account_id} was NOT FOUND. Ask the customer to confirm the account ID."
            account_outcome = "not_found"
        except AccountTimeoutError:
            account_context = f"\n\nAccount lookup: service timed out for {account_id}. Proceed without account details."
            account_outcome = "timeout"

    # 2. Retrieve relevant sections
    retrieved = retrieve(ticket, sections_index, top_k=3, query_vec=query_vec)
    retrieved_ids = {sec["id"] for sec in retrieved}
    context_text = format_context(retrieved) + account_context

    # 3. Call model
    if caller is None:
        caller = lambda t, ctx: call_model_with_context(t, ctx)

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
    a = p.parse_args()
    ticket = a.ticket or (load_ticket(a.case, a.cases_file) if a.case else sys.exit("give --ticket or --case"))

    # Build index (calls the embeddings API once)
    print("Loading knowledge base and building index...", file=sys.stderr)
    sections = build_index(load_sections())
    print(f"Indexed {len(sections)} sections ({len([s for s in sections if s['status']=='current'])} current, "
          f"{len([s for s in sections if s['status']=='archived'])} archived)", file=sys.stderr)

    caller = (lambda t, ctx: a.mock) if a.mock is not None else None
    result = triage_rag(ticket, sections, caller=caller)
    print(json.dumps(result, indent=2, ensure_ascii=False))
