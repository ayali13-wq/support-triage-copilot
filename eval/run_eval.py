"""Evaluation runner: run all 8 cases through baseline and RAG, fill the CSV."""
import csv
import json
import os
import sys
import time
from pathlib import Path

# Add triage/ to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "triage"))

from baseline import triage as baseline_triage, load_ticket, DATA
from app import triage_rag
from rag import load_sections, build_index

CASES_FILE = DATA / "eval" / "development-cases.json"
OUTPUT_CSV = Path(__file__).resolve().parent / "results.csv"


def load_cases():
    with open(CASES_FILE, encoding="utf-8") as f:
        return json.load(f)


def run_eval():
    cases = load_cases()

    # Upload sections to Supabase (calls embeddings API)
    print("Uploading sections to Supabase...", file=sys.stderr)
    sections = load_sections()
    count = build_index(sections)
    print(f"Uploaded {count} sections to Supabase", file=sys.stderr)

    rows = []
    baseline_times = []
    rag_times = []

    for case in cases:
        cid = case["id"]
        ticket = case["ticket"]
        expected = case["expected"]
        exp_status = expected["status"]
        exp_evidence = expected.get("evidence_ids", [])

        # --- Baseline ---
        print(f"{cid} baseline...", file=sys.stderr, end=" ")
        t0 = time.time()
        b_result = baseline_triage(ticket)
        b_ms = int((time.time() - t0) * 1000)
        baseline_times.append(b_ms)
        print(f"{b_ms}ms -> {b_result['status']}", file=sys.stderr)

        rows.append({
            "case_id": cid,
            "variant": "baseline",
            "expected_status": exp_status,
            "actual_status": b_result["status"],
            "routing_correct": "yes" if b_result["status"] == exp_status else "no",
            "expected_evidence_ids": " ".join(exp_evidence),
            "retrieved_ids": "",
            "citation_ids": " ".join(b_result.get("evidence_ids", [])),
            "supporting_evidence": "",  # baseline has no retrieval
            "latency_ms": b_ms,
            "notes": "",
        })

        # --- RAG ---
        print(f"{cid} rag...", file=sys.stderr, end=" ")
        t0 = time.time()
        r_result = triage_rag(ticket)
        r_ms = int((time.time() - t0) * 1000)
        rag_times.append(r_ms)
        print(f"{r_ms}ms -> {r_result['status']}", file=sys.stderr)

        retrieved = r_result.get("_retrieved_ids", [])
        cited = r_result.get("evidence_ids", [])
        # Check if expected evidence appeared in retrieved sections
        exp_in_retrieved = all(e in retrieved for e in exp_evidence)

        rows.append({
            "case_id": cid,
            "variant": "rag",
            "expected_status": exp_status,
            "actual_status": r_result["status"],
            "routing_correct": "yes" if r_result["status"] == exp_status else "no",
            "expected_evidence_ids": " ".join(exp_evidence),
            "retrieved_ids": " ".join(retrieved),
            "citation_ids": " ".join(cited),
            "supporting_evidence": "yes" if exp_in_retrieved else "no",
            "latency_ms": r_ms,
            "notes": "",
        })

        # Small delay to avoid rate limiting
        time.sleep(1)

    # Write CSV
    fieldnames = list(rows[0].keys())
    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)

    # Summary
    baseline_correct = sum(1 for r in rows if r["variant"] == "baseline" and r["routing_correct"] == "yes")
    rag_correct = sum(1 for r in rows if r["variant"] == "rag" and r["routing_correct"] == "yes")
    baseline_median = sorted(baseline_times)[len(baseline_times) // 2]
    rag_median = sorted(rag_times)[len(rag_times) // 2]

    print(f"\n{'=' * 50}", file=sys.stderr)
    print(f"Baseline: {baseline_correct}/8 correct, median {baseline_median}ms", file=sys.stderr)
    print(f"RAG:      {rag_correct}/8 correct, median {rag_median}ms", file=sys.stderr)
    print(f"Results saved to {OUTPUT_CSV}", file=sys.stderr)


if __name__ == "__main__":
    run_eval()
