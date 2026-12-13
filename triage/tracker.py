"""Local ticket store. Saves approved follow-up tickets to a JSON file.

Key behavior:
- A ticket is saved ONLY after a human operator approves it.
- The draft_id is the key: approving the same draft twice creates one ticket, not two.
- The file is easy to inspect (pretty-printed JSON).
"""
import hashlib
import json
from pathlib import Path

DEFAULT_STORE = Path(__file__).resolve().parent.parent / "tracker_data" / "tickets.json"


def make_draft_id(case_id, status, evidence_ids, account_id=None):
    """Create a stable draft ID from the triage result.

    Same input always gives the same ID, so duplicate approvals don't create duplicate tickets.
    """
    parts = f"{case_id}|{status}|{'|'.join(sorted(evidence_ids))}|{account_id or ''}"
    return hashlib.sha256(parts.encode()).hexdigest()[:12]


def make_draft(case_id, triage_result, ticket_text):
    """Create a draft from a triage result. The draft is NOT saved yet."""
    account = triage_result.get("_account_lookup", {})
    draft_id = make_draft_id(
        case_id,
        triage_result["status"],
        triage_result.get("evidence_ids", []),
        account.get("account_id"),
    )
    return {
        "draft_id": draft_id,
        "case_id": case_id,
        "title": f"Escalation: {triage_result['summary'][:80]}",
        "summary": triage_result["summary"],
        "reason": triage_result.get("next_action", ""),
        "evidence_ids": triage_result.get("evidence_ids", []),
        "account_id": account.get("account_id"),
        "ticket_text": ticket_text,
        "status": "pending",  # becomes "approved" or "rejected"
    }


def show_draft(draft):
    """Display the draft for the operator to review."""
    print("=" * 60)
    print(f"  ESCALATION DRAFT  (draft_id: {draft['draft_id']})")
    print("=" * 60)
    print(f"  Title:       {draft['title']}")
    print(f"  Summary:     {draft['summary']}")
    print(f"  Reason:      {draft['reason']}")
    print(f"  Evidence:    {', '.join(draft['evidence_ids']) or 'none'}")
    print(f"  Account ID:  {draft['account_id'] or 'unknown'}")
    print(f"  Ticket text: {draft['ticket_text']}")
    print("=" * 60)


def load_store(path=DEFAULT_STORE):
    """Load the ticket store. Returns a dict keyed by draft_id."""
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_store(store, path=DEFAULT_STORE):
    """Write the ticket store to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(store, f, indent=2, ensure_ascii=False)


def approve_draft(draft, store_path=DEFAULT_STORE):
    """Save an approved draft to the store. Returns (saved: bool, message: str).

    If the draft_id already exists, it's a duplicate — returns False without writing.
    """
    store = load_store(store_path)
    if draft["draft_id"] in store:
        return False, f"Draft {draft['draft_id']} already exists in tracker (duplicate)."
    draft["status"] = "approved"
    store[draft["draft_id"]] = draft
    save_store(store, store_path)
    return True, f"Ticket saved. Tracker now has {len(store)} ticket(s)."


def reject_draft(draft):
    """Mark a draft as rejected. Nothing is saved to the store."""
    draft["status"] = "rejected"
    return f"Draft {draft['draft_id']} rejected. Nothing saved."


def count_tickets(store_path=DEFAULT_STORE):
    """Return the number of tickets in the store."""
    return len(load_store(store_path))
