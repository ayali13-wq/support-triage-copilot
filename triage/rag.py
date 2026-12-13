"""RAG: load knowledge-base sections, embed them, retrieve the most relevant ones."""
import os
import re
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
KB_PATH = DATA / "knowledge-base"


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

        # Parse document-level metadata from the header lines
        doc_id = ""
        status = "current"
        for line in raw.splitlines()[:6]:
            if line.startswith("Document ID:"):
                doc_id = line.split(":", 1)[1].strip()
            elif line.startswith("Status:"):
                status = line.split(":", 1)[1].strip()

        # Split on ## headings.  Each heading looks like:
        #   ## EXP-01#format-entitlement Format entitlement
        parts = re.split(r"(?m)^## ", raw)
        for part in parts[1:]:  # skip everything before the first ##
            first_line, _, body = part.partition("\n")
            # first_line = "EXP-01#format-entitlement Format entitlement"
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

def embed_texts(texts):
    """Call Gemini embeddings API. Returns a list of vectors (list of floats)."""
    from google import genai
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    resp = client.models.embed_content(
        model="gemini-embedding-001",
        contents=texts,
    )
    return [e.values for e in resp.embeddings]


def build_index(sections):
    """Add an 'embedding' field to each section dict (in place). Returns sections."""
    texts = [f"{s['title']}\n{s['text']}" for s in sections]
    vectors = embed_texts(texts)
    for sec, vec in zip(sections, vectors):
        sec["embedding"] = vec
    return sections


# ---------------------------------------------------------------------------
# 3. Retrieval
# ---------------------------------------------------------------------------

def cosine_sim(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(x * x for x in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


def retrieve(query, sections, top_k=3, query_vec=None):
    """Return the top_k most relevant *current* sections for a query string.

    Archived sections are excluded from results so the model uses current policy.
    Pass query_vec to skip the embedding API call (useful for testing).
    """
    if query_vec is None:
        q_vec = embed_texts([query])[0]
    else:
        q_vec = query_vec
    scored = []
    for sec in sections:
        if sec["status"] == "archived":
            continue  # skip superseded documents
        sim = cosine_sim(q_vec, sec["embedding"])
        scored.append((sim, sec))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [sec for _, sec in scored[:top_k]]


def format_context(sections):
    """Format retrieved sections as text to include in the model prompt."""
    parts = []
    for sec in sections:
        parts.append(f"[{sec['id']}] {sec['title']}\n{sec['text']}")
    return "\n\n---\n\n".join(parts)
