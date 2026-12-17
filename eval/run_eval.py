"""Evaluation runner: run all 8 cases through the baseline and RAG, fill the CSV.

For each case:
  1. The account lookup (MCP) runs once; the baseline and RAG get the same account context.
  2. Baseline: ticket + account context -> model.  RAG: + top-3 retrieved sections.
  3. Both answers are scored on:
     - routing_correct       status equals the expected status
     - supporting_evidence   are the answer's claims supported by the inputs the model got?
                             (yes / partial / no, judged by the same model; reason in notes)
     - expected_in_retrieved RAG only: did the expected sections appear in the top 3?
     - latency_ms            account lookup + that version's own pipeline (judge excluded)
  Rate-limited calls (429 / 503) are retried after a pause. A run whose model call still
  fails is marked routing_correct=error and left out of the counts, so an API failure is
  never scored as an answer (the app's fallback answer is needs_info, which could look right).

Usage:
  python eval/run_eval.py                 -> eval/results.csv, eval/summary.md
  python eval/run_eval.py --before-fix    -> RAG without the D5 prompt rule:
                                             eval/results_before_fix.csv, eval/summary_before_fix.md
  python eval/run_eval.py --skip-upload   -> reuse the sections already in Supabase
  python eval/run_eval.py --cases eval/unseen-cases.txt --name unseen
                                          -> new cases: a .json file in the development-cases format
                                             (`expected` optional) or a .txt file with one ticket per
                                             line (ids U1, U2, ...); writes results_unseen.csv, summary_unseen.md
The `expected` answers stay in this runner; the app only sees the ticket text.
"""
import argparse
import csv
import json
import os
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "triage"))

from baseline import triage as baseline_triage, DATA, MODEL  # noqa: E402
from app import triage_rag  # noqa: E402
from mcp_client import account_context_for  # noqa: E402
from schema import parse_json  # noqa: E402
import settings  # noqa: E402

CASES_FILE = DATA / "eval" / "development-cases.json"
EVAL_DIR = Path(__file__).resolve().parent

FIELDS = ["case_id", "variant", "expected_status", "actual_status", "routing_correct",
          "expected_evidence_ids", "retrieved_ids", "citation_ids", "supporting_evidence",
          "expected_in_retrieved", "latency_ms", "notes"]

JUDGE_PROMPT = """You check whether a support triage answer is supported by its inputs.
You get INPUTS (the customer ticket plus everything else the assistant was given) and the ANSWER.
Decide whether the factual claims in the answer's summary, next_action and question
(policies, plan rules, time thresholds, account details, causes) are stated in or follow
directly from the INPUTS. Restating the ticket is supported. Asking the customer for a
missing detail makes no factual claim. General advice not found in the inputs is unsupported.
Return ONLY JSON: {"verdict": "yes" | "partial" | "no", "reason": "<one short sentence>"}
- yes: every factual claim is supported
- partial: the main claim is supported but some detail is not
- no: the main claim is not supported by the inputs"""


RATE_LIMIT_MARKERS = ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE", "ServerError")
RETRY_WAITS = (20, 40, 60)  # seconds between attempts when the API is busy or rate-limited


def is_api_failure(text):
    return any(m in (text or "") for m in RATE_LIMIT_MARKERS)


def with_retries(call, failed, label):
    """Run call(); while failed(result) says the API was busy, wait and try again."""
    result = call()
    for wait in RETRY_WAITS:
        if not failed(result):
            break
        print(f"   {label}: API busy or rate-limited, waiting {wait}s and retrying", file=sys.stderr)
        time.sleep(wait)
        result = call()
    return result


def judge_claims(ticket, inputs, result):
    """Ask the model whether the answer's claims are supported by what it was given."""
    from google import genai
    from google.genai import types
    answer = {k: result.get(k) for k in ("status", "summary", "next_action", "question", "evidence_ids")}
    message = f"INPUTS:\nTicket:\n{ticket}\n\n{inputs or '(no other inputs)'}\n\nANSWER:\n{json.dumps(answer, ensure_ascii=False)}"
    try:
        client = genai.Client(api_key=settings.require("GEMINI_API_KEY"))
        resp = client.models.generate_content(
            model=MODEL, contents=message,
            config=types.GenerateContentConfig(system_instruction=JUDGE_PROMPT,
                                               response_mime_type="application/json", temperature=0),
        )
        data = parse_json(resp.text or "")
        verdict = str(data.get("verdict", "")).lower()
        return (verdict if verdict in ("yes", "partial", "no") else "error"), str(data.get("reason", ""))
    except Exception as e:  # keep the run going; the row shows the judge failed
        return "error", f"judge failed: {type(e).__name__}: {str(e)[:80]}"


def load_cases(path=CASES_FILE):
    """Cases from a JSON file (development-cases format) or a text file with one ticket per line."""
    path = Path(path)
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        cases = json.loads(text)
    else:
        tickets = [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]
        cases = [{"id": f"U{i}", "ticket": t} for i, t in enumerate(tickets, 1)]
    for i, case in enumerate(cases, 1):
        case.setdefault("id", f"U{i}")
        case.setdefault("expected", {})
    return cases


def run_eval(before_fix=False, skip_upload=False, judge=judge_claims, cases_file=CASES_FILE, name=""):
    suffix = ("_" + name if name else "") + ("_before_fix" if before_fix else "")
    out_csv = EVAL_DIR / f"results{suffix}.csv"
    out_summary = EVAL_DIR / f"summary{suffix}.md"

    if not skip_upload:
        from rag import load_sections, build_index
        print("Uploading sections to Supabase...", file=sys.stderr)
        print(f"Uploaded {build_index(load_sections())} sections", file=sys.stderr)

    rows, times = [], {"baseline": [], "rag": []}
    for case in load_cases(cases_file):
        cid, ticket, expected = case["id"], case["ticket"], case["expected"]
        has_expected = "status" in expected
        exp_evidence = expected.get("evidence_ids", [])

        # Shared account lookup: the same context goes to both versions.
        t0 = time.time()
        account = account_context_for(ticket)
        lookup_ms = int((time.time() - t0) * 1000)
        account_note = f"account {account['account_id']}: {account['outcome']}" if account["account_id"] else ""

        def model_failed(r):
            return is_api_failure(r.get("error"))

        def timed(call):
            # Latency of the attempt that counted (waits between retries are not included).
            def run():
                t0 = time.time()
                r = call()
                r["_ms"] = lookup_ms + int((time.time() - t0) * 1000)
                return r
            return run

        runs = {
            "baseline": with_retries(
                timed(lambda: baseline_triage(ticket, account_context=account["context"])),
                model_failed, f"{cid} baseline"),
            "rag": with_retries(
                timed(lambda: triage_rag(ticket, account=account, with_d5_fix=not before_fix)),
                model_failed, f"{cid} rag"),
        }

        for variant in ("baseline", "rag"):
            result = runs[variant]
            ms = result.pop("_ms")
            api_failed = model_failed(result)
            if not api_failed:
                times[variant].append(ms)
            inputs = result.get("_inputs") if variant == "rag" else account["context"]
            if api_failed:
                verdict, reason = "error", "not judged: the model call failed"
            else:
                verdict, reason = with_retries(lambda: judge(ticket, inputs, result),
                                               lambda v: v[0] == "error" and is_api_failure(v[1]),
                                               f"{cid} {variant} judge")
            retrieved = result.get("_retrieved_ids", []) if variant == "rag" else []
            rows.append({
                "case_id": cid,
                "variant": variant,
                "expected_status": expected.get("status", ""),
                "actual_status": result["status"],
                "routing_correct": "error" if api_failed
                                   else ("n/a" if not has_expected
                                         else ("yes" if result["status"] == expected["status"] else "no")),
                "expected_evidence_ids": " ".join(exp_evidence),
                "retrieved_ids": " ".join(retrieved),
                "citation_ids": " ".join(result.get("evidence_ids", [])),
                "supporting_evidence": verdict,
                "expected_in_retrieved": ("yes" if all(e in retrieved for e in exp_evidence) else "no")
                                         if variant == "rag" and exp_evidence else "",
                "latency_ms": ms,
                "notes": "; ".join(x for x in (account_note, reason, (result.get("error") or "")[:120]) if x),
            })
            print(f"{cid} {variant:8} {ms:5}ms -> {result['status']:10} claims supported: {verdict}",
                  file=sys.stderr)
        time.sleep(4)  # pace the requests to stay under the free-tier per-minute limit

    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)

    summary = summarize(rows, times, before_fix)
    out_summary.write_text(summary, encoding="utf-8")
    print("\n" + summary, file=sys.stderr)
    print(f"Saved {out_csv.name} and {out_summary.name}", file=sys.stderr)
    return rows


def median(values):
    return f"{statistics.median(values):.0f} ms" if values else "n/a"


def summarize(rows, times, before_fix):
    def count(variant, field, value="yes"):
        return sum(1 for r in rows if r["variant"] == variant and r[field] == value)

    def scored(variant):  # runs whose model call worked
        return sum(1 for r in rows if r["variant"] == variant and r["routing_correct"] != "error")

    def with_expected(variant):  # scored runs that have an expected status
        return sum(1 for r in rows if r["variant"] == variant and r["routing_correct"] in ("yes", "no"))

    nb, nr = scored("baseline"), scored("rag")
    eb, er = with_expected("baseline"), with_expected("rag")
    lines = [
        f"# Evaluation summary{' (RAG before the D5 fix)' if before_fix else ''}",
        "",
        f"Model: `{MODEL}`. Same model, output schema and account lookup context for both versions.",
        "",
        "| | Baseline | RAG |",
        "|---|---|---|",
        f"| Correct status | {count('baseline', 'routing_correct')}/{eb} | {count('rag', 'routing_correct')}/{er} |"
        if eb or er else "| Correct status | n/a (no expected answers) | n/a |",
        f"| Claims supported by inputs (yes) | {count('baseline', 'supporting_evidence')}/{nb} "
        f"| {count('rag', 'supporting_evidence')}/{nr} |",
        f"| Expected evidence in top 3 retrieved | n/a | {count('rag', 'expected_in_retrieved')}/"
        f"{sum(1 for r in rows if r['variant'] == 'rag' and r['expected_in_retrieved'])} |",
        f"| Median latency | {median(times['baseline'])} | {median(times['rag'])} |",
        f"| Runs that failed (API errors, not counted) | {count('baseline', 'routing_correct', 'error')} "
        f"| {count('rag', 'routing_correct', 'error')} |",
        "",
        "Wrong status: " + (", ".join(f"{r['case_id']} {r['variant']} ({r['actual_status']}, expected "
                                      f"{r['expected_status']})" for r in rows if r["routing_correct"] == "no")
                            or "none"),
        "",
        "| Case | Baseline status | RAG status | RAG citations |",
        "|---|---|---|---|",
    ]
    by_case = {}
    for r in rows:
        by_case.setdefault(r["case_id"], {})[r["variant"]] = r
    for cid, v in by_case.items():
        b, g = v.get("baseline", {}), v.get("rag", {})
        lines.append(f"| {cid} | {b.get('actual_status', '')} | {g.get('actual_status', '')} "
                     f"| {g.get('citation_ids', '') or '-'} |")
    lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--before-fix", action="store_true", help="RAG without the D5 prompt rule")
    p.add_argument("--skip-upload", action="store_true", help="reuse sections already in Supabase")
    p.add_argument("--cases", default=str(CASES_FILE), help="cases file: .json or .txt (one ticket per line)")
    p.add_argument("--name", default="", help="suffix for the output files, e.g. unseen")
    a = p.parse_args()
    settings.check_or_exit()
    run_eval(before_fix=a.before_fix, skip_upload=a.skip_upload, cases_file=a.cases, name=a.name)
