"""Ticket store. Saves approved follow-up tickets to Supabase, or to a local JSON file.

Key behavior:
- A ticket is saved ONLY after a human operator approves it.
- The draft_id is the key: approving the same draft twice creates one ticket, not two.
- save_ticket() writes to the Supabase table `tickets` (see supabase_setup.sql). If the
  database cannot be used (no keys, no table, no permission, network error), it saves to
  tracker_data/tickets.json instead and returns a warning that the UI shows.
- Functions given an explicit store path (the tests) use only the JSON file.
"""
import hashlib
import json
import os
from pathlib import Path

DEFAULT_STORE = Path(__file__).resolve().parent.parent / "tracker_data" / "tickets.json"
DB_TABLE = "tickets"
DB_COLUMNS = ("draft_id", "case_id", "title", "summary", "reason", "evidence_ids",
              "account_id", "ticket_text", "status")


def default_case_id(ticket_text):
    """Case ID for a ticket typed without one, e.g. T-3f9a2c.

    Derived from the normalized ticket text, so the same ticket always gets the same ID
    and its draft ID stays stable across reruns (no duplicate tickets).
    """
    normalized = " ".join(ticket_text.split()).lower()
    return "T-" + hashlib.sha256(normalized.encode()).hexdigest()[:6]


def make_draft_id(case_id, ticket_text):
    """Create a stable draft ID from the ticket itself (case ID + normalized ticket text).

    It does not depend on model output, so rerunning triage on the same ticket (which may
    cite slightly different evidence) still gives the same ID and cannot create a duplicate.
    """
    normalized = " ".join(ticket_text.split()).lower()
    return hashlib.sha256(f"{case_id}|{normalized}".encode()).hexdigest()[:12]


def make_draft(case_id, triage_result, ticket_text):
    """Create a draft from a triage result. The draft is NOT saved yet."""
    account = triage_result.get("_account_lookup", {})
    draft_id = make_draft_id(case_id, ticket_text)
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


def count_json(store_path=DEFAULT_STORE):
    """Number of tickets in the local JSON file."""
    return len(load_store(store_path))


# ---------------------------------------------------------------------------
# Supabase, with the JSON file as fallback
# ---------------------------------------------------------------------------

class StorageUnavailable(RuntimeError):
    pass


def _db():
    """Supabase client, or StorageUnavailable with a short reason."""
    try:
        import settings  # noqa: F401  loads .env into the environment
    except Exception:
        pass
    url = os.environ.get("SUPABASE_URL", "").strip()
    key = os.environ.get("SUPABASE_KEY", "").strip()
    if not url or not key:
        raise StorageUnavailable("SUPABASE_URL and SUPABASE_KEY are not set")
    try:
        from supabase import create_client
        return create_client(url, key)
    except Exception as e:
        raise StorageUnavailable(f"cannot connect: {_short(e)}") from e


def _short(e):
    text = getattr(e, "message", None) or str(e) or type(e).__name__
    return " ".join(str(text).split())[:160]


def _json_fallback(draft, reason):
    saved, msg = approve_draft(draft, DEFAULT_STORE)
    warning = (f"The database could not be used ({reason}). "
               f"The ticket was saved to the local file tracker_data/tickets.json instead.")
    return {"saved": saved, "backend": "json", "message": msg, "warning": warning}


def save_ticket(draft):
    """Save an approved draft: Supabase first, the JSON file if the database cannot be used.

    Returns a dict: saved (bool), backend ("supabase" or "json"), message, warning (or None).
    """
    try:
        sb = _db()
    except StorageUnavailable as e:
        return _json_fallback(draft, str(e))
    row = {k: draft.get(k) for k in DB_COLUMNS}
    row["status"] = "approved"
    try:
        existing = sb.table(DB_TABLE).select("draft_id").eq("draft_id", row["draft_id"]).execute()
        if existing.data:
            return {"saved": False, "backend": "supabase", "warning": None,
                    "message": f"Draft {row['draft_id']} already exists in the database (duplicate)."}
        sb.table(DB_TABLE).insert(row).execute()
    except Exception as e:
        if "23505" in str(e) or "duplicate key" in str(e):  # a concurrent retry won the race
            return {"saved": False, "backend": "supabase", "warning": None,
                    "message": f"Draft {row['draft_id']} already exists in the database (duplicate)."}
        return _json_fallback(draft, _short(e))
    draft["status"] = "approved"
    return {"saved": True, "backend": "supabase", "warning": None,
            "message": f"Ticket saved to the Supabase table '{DB_TABLE}'."}


def storage_status():
    """(backend, ticket count, reason). backend is "supabase" or "json"; reason says why not the DB."""
    try:
        sb = _db()
        r = sb.table(DB_TABLE).select("draft_id", count="exact").limit(1).execute()
        return "supabase", r.count or 0, None
    except Exception as e:
        reason = str(e) if isinstance(e, StorageUnavailable) else _short(e)
        return "json", count_json(), reason


def count_tickets(store_path=None):
    """Number of saved tickets: in the given JSON file, or wherever tickets are saved now."""
    if store_path is not None:
        return count_json(store_path)
    return storage_status()[1]
