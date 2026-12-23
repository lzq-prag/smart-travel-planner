-- 0001 知识库（攻略、片段与向量）
-- V0.3 修订：首次执行前对齐《需求与设计文档》7.5/7.6 字段字典。
-- 本文件尚未在任何数据库执行；执行前请确认目标库为空且已安装 pgvector。
-- 语义：cities 为城市目录；documents 为攻略来源；chunks 为切片与向量。
-- 枚举以 CHECK 约束实现（与文档的 enum 语义一致，便于后续演进）。

BEGIN;

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE cities (
    code varchar(6) PRIMARY KEY CHECK (code ~ '^[0-9]{6}$'),
    name text NOT NULL,
    provider_city_code text,
    enabled boolean NOT NULL DEFAULT false
);

-- 内部城市码与供应商城市码一对一；高德映射保存市级 adcode；POI 区县 adcode 需映射到市级。
CREATE UNIQUE INDEX cities_provider_code_key
    ON cities (provider_city_code)
    WHERE provider_city_code IS NOT NULL;

CREATE TABLE documents (
    id uuid PRIMARY KEY,
    city_code varchar(6) NOT NULL REFERENCES cities(code),
    title text NOT NULL,
    source_url text,
    local_ref text,
    license_note text,
    content_hash text NOT NULL,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, city_code),
    UNIQUE (city_code, content_hash)
);

-- 检索与 has_local_guides 派生都按 (city_code, status) 过滤。
CREATE INDEX documents_city_status ON documents (city_code, status);

CREATE TABLE chunks (
    id uuid PRIMARY KEY,
    document_id uuid NOT NULL,
    city_code varchar(6) NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    content text NOT NULL,
    embedding vector(1024) NOT NULL,
    embedding_model text NOT NULL,
    index_version text NOT NULL,
    FOREIGN KEY (document_id, city_code) REFERENCES documents (id, city_code),
    UNIQUE (document_id, ordinal, embedding_model, index_version)
);

CREATE INDEX chunks_city_model_version ON chunks (city_code, embedding_model, index_version);

COMMIT;
