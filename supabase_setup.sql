-- Run this in Supabase SQL Editor (Dashboard > SQL Editor > New query)

-- 1. Enable the pgvector extension
create extension if not exists vector;

-- 2. Create the knowledge-base sections table with an embedding column
create table if not exists kb_sections (
  id          text primary key,       -- e.g. "EXP-01#format-entitlement"
  doc_id      text not null,          -- e.g. "EXP-01"
  status      text not null default 'current',  -- "current" or "archived"
  title       text not null,
  body        text not null,
  embedding   vector(768)             -- gemini-embedding-001 with output_dimensionality=768
);

-- 3. Create an index for fast similarity search (HNSW supports up to 4000 dims)
create index if not exists kb_sections_embedding_idx
  on kb_sections
  using ivfflat (embedding vector_cosine_ops)
  with (lists = 10);

-- 4. Create a function to search by cosine similarity
create or replace function match_sections(
  query_embedding vector(768),
  match_count int default 3,
  filter_status text default 'current'
)
returns table (
  id          text,
  doc_id      text,
  status      text,
  title       text,
  body        text,
  similarity  float
)
language plpgsql
as $$
begin
  return query
    select
      kb_sections.id,
      kb_sections.doc_id,
      kb_sections.status,
      kb_sections.title,
      kb_sections.body,
      1 - (kb_sections.embedding <=> query_embedding) as similarity
    from kb_sections
    where kb_sections.status = filter_status
    order by kb_sections.embedding <=> query_embedding
    limit match_count;
end;
$$;

-- 5. Approved follow-up tickets (written only after an operator approves a draft).
--    draft_id is the primary key, so the same draft can never be saved twice.
--    Without this table (or without access to it) the app saves to tracker_data/tickets.json
--    and shows a message in the UI.
create table if not exists tickets (
  draft_id     text primary key,
  case_id      text not null,
  title        text not null,
  summary      text not null,
  reason       text,
  evidence_ids jsonb not null default '[]'::jsonb,
  account_id   text,
  ticket_text  text not null,
  status       text not null default 'approved',
  created_at   timestamptz not null default now()
);
