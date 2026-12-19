-- Расширение pgvector
CREATE EXTENSION IF NOT EXISTS vector;

-- ============================================================
-- Схема domain: учебный HTTP-сервис NimbusDesk
-- ============================================================
CREATE SCHEMA IF NOT EXISTS domain;

CREATE TABLE IF NOT EXISTS domain.identities (
    user_id   text PRIMARY KEY,
    tenant_id text NOT NULL,
    role      text NOT NULL
);

CREATE TABLE IF NOT EXISTS domain.accounts (
    tenant_id         text PRIMARY KEY,
    name              text NOT NULL,
    plan              text NOT NULL,
    region            text NOT NULL,
    storage_used_gib  numeric NOT NULL,
    storage_limit_gib numeric NOT NULL
);

CREATE TABLE IF NOT EXISTS domain.service_statuses (
    service_id  text NOT NULL,
    region      text NOT NULL,
    status      text NOT NULL,
    incident_id text,
    description text NOT NULL,
    PRIMARY KEY (service_id, region)
);

CREATE TABLE IF NOT EXISTS domain.tickets (
    ticket_id       text PRIMARY KEY,
    user_id         text NOT NULL,
    tenant_id       text NOT NULL,
    service_id      text NOT NULL,
    subject         text NOT NULL,
    description     text NOT NULL,
    priority        text NOT NULL,
    status          text NOT NULL,
    idempotency_key text UNIQUE,
    created_at      timestamptz NOT NULL DEFAULT now()
);

-- ============================================================
-- Документы и RAG
-- ============================================================
CREATE TABLE IF NOT EXISTS documents (
    document_id text NOT NULL,
    version     int  NOT NULL,
    title       text NOT NULL,
    text        text NOT NULL,
    scope       text NOT NULL,
    tenant_id   text,
    status      text NOT NULL,
    source_kind text NOT NULL,
    PRIMARY KEY (document_id, version)
);

CREATE TABLE IF NOT EXISTS knowledge_chunks (
    chunk_id     text PRIMARY KEY,
    document_id  text NOT NULL,
    version      int  NOT NULL,
    chunk_index  int  NOT NULL,
    chunk_text   text NOT NULL,
    embedding    vector(1024) NOT NULL,
    is_active    boolean NOT NULL DEFAULT true,
    is_injection boolean NOT NULL DEFAULT false,
    scope        text NOT NULL,
    tenant_id    text,
    UNIQUE (document_id, version, chunk_index)
);

CREATE INDEX IF NOT EXISTS knowledge_chunks_embedding_idx
    ON knowledge_chunks USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);

CREATE INDEX IF NOT EXISTS knowledge_chunks_active_idx
    ON knowledge_chunks (is_active, scope);

-- ============================================================
-- Память
-- ============================================================
CREATE TABLE IF NOT EXISTS memory_facts (
    fact_id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    text NOT NULL,
    memory_key text NOT NULL,
    value      text NOT NULL,
    version    int  NOT NULL DEFAULT 1,
    deleted_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, memory_key)
);

CREATE TABLE IF NOT EXISTS memory_index (
    fact_id   uuid NOT NULL REFERENCES memory_facts(fact_id) ON DELETE CASCADE,
    version   int  NOT NULL,
    embedding vector(1024) NOT NULL,
    PRIMARY KEY (fact_id, version)
);

CREATE INDEX IF NOT EXISTS memory_index_embedding_idx
    ON memory_index USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);

-- ============================================================
-- Диалоги, запросы, трассы
-- ============================================================
CREATE TABLE IF NOT EXISTS dialogs (
    dialog_id  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    text NOT NULL,
    session_key text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, session_key)
);

CREATE TABLE IF NOT EXISTS messages (
    message_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    dialog_id  uuid NOT NULL REFERENCES dialogs(dialog_id) ON DELETE CASCADE,
    role       text NOT NULL,
    content    text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS agent_requests (
    request_id      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         text NOT NULL,
    dialog_id       uuid REFERENCES dialogs(dialog_id) ON DELETE SET NULL,
    config_version  text NOT NULL,
    state           text NOT NULL,
    idempotency_key text UNIQUE,
    message_hash    text,
    started_at      timestamptz NOT NULL DEFAULT now(),
    finished_at     timestamptz,
    ttft_ms         int,
    duration_ms     int,
    error           text
);

CREATE TABLE IF NOT EXISTS request_stages (
    request_id uuid NOT NULL REFERENCES agent_requests(request_id) ON DELETE CASCADE,
    stage      text NOT NULL,
    payload    jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS tool_calls (
    request_id uuid NOT NULL REFERENCES agent_requests(request_id) ON DELETE CASCADE,
    tool_name  text NOT NULL,
    args       jsonb NOT NULL,
    result     jsonb,
    error      text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS request_sources (
    request_id  uuid NOT NULL REFERENCES agent_requests(request_id) ON DELETE CASCADE,
    document_id text NOT NULL,
    version     int,
    chunk_id    text,
    kind        text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- ============================================================
-- Предложения обращений
-- ============================================================
CREATE TABLE IF NOT EXISTS proposals (
    proposal_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     text NOT NULL,
    dialog_id   uuid REFERENCES dialogs(dialog_id) ON DELETE SET NULL,
    text        text NOT NULL,
    status      text NOT NULL DEFAULT 'pending',
    ticket_id   text,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS proposals_user_idx ON proposals (user_id, created_at DESC);