"""Baseline triage: ticket text (+ account lookup context) -> model -> validated result. No retrieval.

The baseline gets the same account lookup context as the RAG version, so the evaluation
compares only the effect of document retrieval.
"""
import argparse
import json
import os
import sys
from pathlib import Path
import settings

# Set GEMINI_MODEL to the model name shown in Google AI Studio; keep it fixed across eval runs.
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
DATA = Path(__file__).resolve().parent.parent / "data"
STATUSES = {"recommend", "needs_info", "escalate"}

SYSTEM_PROMPT = """You are a support triage assistant for a software company.
Given one customer ticket (and account information from a lookup, when available), return ONLY a JSON object with these keys:
- status: one of "recommend" (you can give a next step), "needs_info" (a specific detail is missing), "escalate" (needs investigation)
- summary: one or two sentences describing the issue
- evidence_ids: list of document section IDs you rely on (use [] if you have none)
- next_action: what the support engineer should do or share (required for recommend and escalate)
- question: the specific question to ask the customer (required for needs_info)
Do not invent section IDs. Output JSON only, no extra text."""


class ValidationError(Exception):
    pass


def validate(data):
    """Check the model output against the schema. Raises ValidationError with a useful message."""
    if not isinstance(data, dict):
        raise ValidationError("output is not a JSON object")
    if data.get("status") not in STATUSES:
        raise ValidationError(f"status must be one of {sorted(STATUSES)}, got {data.get('status')!r}")
    if not isinstance(data.get("summary"), str) or not data["summary"].strip():
        raise ValidationError("summary must be a non-empty string")
    ids = data.get("evidence_ids", [])
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise ValidationError("evidence_ids must be a list of strings")
    if data["status"] == "needs_info":
        if not isinstance(data.get("question"), str) or not data["question"].strip():
            raise ValidationError("needs_info requires a non-empty question")
    else:
        if not isinstance(data.get("next_action"), str) or not data["next_action"].strip():
            raise ValidationError(f"{data['status']} requires a non-empty next_action")
    return {
        "status": data["status"],
        "summary": data["summary"].strip(),
        "evidence_ids": ids,
        "next_action": data.get("next_action"),
        "question": data.get("question"),
    }


def parse_json(text):
    text = text.strip()
    if text.startswith("```"):  # tolerate a code fence
        text = text.strip("`")
        text = text[text.find("{"):]
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ValidationError(f"output is not valid JSON: {e}")


def build_message(ticket, account_context=""):
    message = f"Ticket:\n{ticket}"
    if account_context:
        message += f"\n\n---\n{account_context}"
    return message


def call_model(ticket, account_context=""):
    from google import genai  # imported lazily so tests work without the package
    from google.genai import types
    client = genai.Client(api_key=settings.require("GEMINI_API_KEY"))
    resp = client.models.generate_content(
        model=MODEL,
        contents=build_message(ticket, account_context),
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            response_mime_type="application/json",
            temperature=0,
        ),
    )
    return resp.text or ""


def triage(ticket, caller=call_model, retries=1, account_context=""):
    """Return a validated result. On repeated invalid output, fall back to a safe needs_info.

    account_context: text from mcp_client.account_context_for(ticket)["context"], or "".
    """
    last_error = None
    for _ in range(retries + 1):
        try:
            raw = caller(ticket, account_context)
        except Exception as e:  # API errors (wrong model, bad key, rate limit, network): don't crash
            last_error = f"model call failed: {type(e).__name__}: {str(e)[:300]}"
            continue
        try:
            return validate(parse_json(raw))
        except ValidationError as e:
            last_error = str(e)
    return {
        "status": "needs_info",
        "summary": "The model did not return a valid result.",
        "evidence_ids": [],
        "next_action": None,
        "question": "Triage failed; a support engineer should review this ticket manually.",
        "error": last_error,
    }


def load_ticket(case_id, path):
    with open(path, encoding="utf-8") as f:
        for case in json.load(f):
            if case["id"] == case_id:
                return case["ticket"]  # only the ticket text; "expected" stays out of the app
    sys.exit(f"case {case_id} not found")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--ticket", help="ticket text")
    p.add_argument("--case", help="case ID from the cases file, e.g. D4")
    p.add_argument("--cases-file", default=str(DATA / "eval" / "development-cases.json"))
    p.add_argument("--mock", help="use this raw string instead of calling the model (for testing)")
    a = p.parse_args()
    import settings
    if a.mock is None:
        settings.check_or_exit(("GEMINI_API_KEY",))
    ticket = a.ticket or (load_ticket(a.case, a.cases_file) if a.case else sys.exit("give --ticket or --case"))
    caller = (lambda t, ctx: a.mock) if a.mock is not None else call_model
    from mcp_client import account_context_for  # same MCP lookup as the RAG version
    account = account_context_for(ticket)
    print(json.dumps(triage(ticket, caller, account_context=account["context"]), indent=2, ensure_ascii=False))
