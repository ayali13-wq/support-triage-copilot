"""RAG: load knowledge-base sections, embed them, store in Supabase, retrieve."""
import os
import re
from pathlib import Path

from supabase import create_client
import settings

DATA = Path(__file__).resolve().parent.parent / "data"
KB_PATH = DATA / "knowledge-base"


def _get_supabase():
    return create_client(
        settings.require("SUPABASE_URL"),
        settings.require("SUPABASE_KEY"),
    )


# ---------------------------------------------------------------------------
# 1. Parse knowledge-base documents into sections
# ---------------------------------------------------------------------------

def load_sections(kb_path=KB_PATH):
    """Read every .md file in the knowledge base and split on ## headings.

    Returns a list of dicts:
        {"id": "EXP-01#format-entitlement", "doc_id": "EXP-01",
         "status": "current", "title": "Format entitlement", "text": "..."}
    """
    sections = []
    for md_file in sorted(kb_path.glob("*.md")):
        raw = md_file.read_text(encoding="utf-8")

        doc_id = ""
        status = "current"
        for line in raw.splitlines()[:6]:
            if line.startswith("Document ID:"):
                doc_id = line.split(":", 1)[1].strip()
            elif line.startswith("Status:"):
                status = line.split(":", 1)[1].strip()

        parts = re.split(r"(?m)^## ", raw)
        for part in parts[1:]:
            first_line, _, body = part.partition("\n")
            tokens = first_line.split(None, 1)
            section_id = tokens[0] if tokens else ""
            title = tokens[1].strip() if len(tokens) > 1 else ""
            sections.append({
                "id": section_id,
                "doc_id": doc_id,
                "status": status,
                "title": title,
                "text": body.strip(),
            })
    return sections


# ---------------------------------------------------------------------------
# 2. Embeddings
# ---------------------------------------------------------------------------

EMBED_DIMS = 768

def embed_texts(texts):
    """Call Gemini embeddings API with reduced dimensions for pgvector compatibility."""
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=settings.require("GEMINI_API_KEY"))
    resp = client.models.embed_content(
        model="gemini-embedding-001",
        contents=texts,
        config=types.EmbedContentConfig(output_dimensionality=EMBED_DIMS),
    )
    return [e.values for e in resp.embeddings]


# ---------------------------------------------------------------------------
# 3. Supabase vector store
# ---------------------------------------------------------------------------

def upsert_sections(sections):
    """Embed all sections and upsert them into the Supabase kb_sections table."""
    texts = [f"{s['title']}\n{s['text']}" for s in sections]
    vectors = embed_texts(texts)

    sb = _get_supabase()
    rows = []
    for sec, vec in zip(sections, vectors):
        rows.append({
            "id": sec["id"],
            "doc_id": sec["doc_id"],
            "status": sec["status"],
            "title": sec["title"],
            "body": sec["text"],
            "embedding": vec,
        })

    sb.table("kb_sections").upsert(rows).execute()
    return len(rows)


def retrieve(query, top_k=3, query_vec=None):
    """Return the top_k most relevant *current* sections from Supabase.

    Archived sections are excluded by the database function.
    Pass query_vec to skip the embedding API call (useful for testing).
    """
    if query_vec is None:
        q_vec = embed_texts([query])[0]
    else:
        q_vec = query_vec

    sb = _get_supabase()
    result = sb.rpc("match_sections", {
        "query_embedding": q_vec,
        "match_count": top_k,
        "filter_status": "current",
    }).execute()

    sections = []
    for row in result.data:
        sections.append({
            "id": row["id"],
            "doc_id": row["doc_id"],
            "status": row["status"],
            "title": row["title"],
            "text": row["body"],
        })
    return sections


# ---------------------------------------------------------------------------
# 4. Build index (one-time upload to Supabase)
# ---------------------------------------------------------------------------

def build_index(sections):
    """Embed sections and store them in Supabase. Returns section count."""
    count = upsert_sections(sections)
    return count


# ---------------------------------------------------------------------------
# 5. Format context for the model prompt
# ---------------------------------------------------------------------------

def format_context(sections):
    """Format retrieved sections as text to include in the model prompt."""
    parts = []
    for sec in sections:
        parts.append(f"[{sec['id']}] {sec['title']}\n{sec['text']}")
    return "\n\n---\n\n".join(parts)
