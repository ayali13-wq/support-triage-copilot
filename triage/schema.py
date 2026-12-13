"""Shared output schema, validation and JSON parsing for both baseline and RAG."""
import json

STATUSES = {"recommend", "needs_info", "escalate"}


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
    """Parse JSON from raw model output, tolerating code fences."""
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):]
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ValidationError(f"output is not valid JSON: {e}")
