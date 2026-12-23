-- 0004 行程、版本、日程、预算、证据、任务与导出（F04—F09）
-- 依赖：0001（cities、chunks）、0002（users）、0003（pois）。
-- 语义：itineraries 为账号名下主记录；revisions 为不可变版本；确认版本不可修改。
-- 枚举以 CHECK 约束实现，与《需求与设计文档》7.5/7.6 的 enum 语义一致。

BEGIN;

CREATE TABLE itineraries (
    id uuid PRIMARY KEY,
    owner_user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
    city_code varchar(6) NOT NULL REFERENCES cities (code),
    status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'confirmed', 'deleted')),
    -- 指向同一行程下已确认的版本；跨表归属由应用校验，FK 在 revisions 建表后补。
    current_revision_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    deleted_at timestamptz
);

-- 历史列表：按账号过滤、按更新时间倒序，只取未删除记录。
CREATE INDEX itineraries_owner_list ON itineraries (owner_user_id, updated_at DESC)
    WHERE deleted_at IS NULL;
CREATE INDEX itineraries_city ON itineraries (city_code);

CREATE TABLE revisions (
    id uuid PRIMARY KEY,
    itinerary_id uuid NOT NULL REFERENCES itineraries (id) ON DELETE CASCADE,
    revision_no integer NOT NULL CHECK (revision_no >= 1),
    parent_revision_id uuid REFERENCES revisions (id),
    status text NOT NULL DEFAULT 'candidate' CHECK (status IN ('candidate', 'confirmed', 'rejected')),
    -- 生成时的需求快照；确认版本内不可修改。
    request_snapshot jsonb NOT NULL,
    summary text NOT NULL DEFAULT '',
    total_fen bigint NOT NULL CHECK (total_fen >= 0),
    warnings jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (itinerary_id, revision_no)
);

CREATE INDEX revisions_itinerary ON revisions (itinerary_id, revision_no DESC);

-- 补：当前版本外键（可延迟校验，便于同一事务内先建版本再切当前版本）。
ALTER TABLE itineraries
    ADD CONSTRAINT itineraries_current_revision_fk
    FOREIGN KEY (current_revision_id) REFERENCES revisions (id)
    DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE activities (
    id uuid PRIMARY KEY,
    revision_id uuid NOT NULL REFERENCES revisions (id) ON DELETE CASCADE,
    activity_key text NOT NULL,
    day_index integer NOT NULL CHECK (day_index BETWEEN 1 AND 5),
    order_index integer NOT NULL CHECK (order_index >= 1),
    kind text NOT NULL CHECK (kind IN ('attraction', 'meal', 'stay', 'free')),
    -- 具名地点必须可追溯；区域建议可为空，但标题需注明“区域建议”。
    poi_id uuid REFERENCES pois (id),
    title text NOT NULL,
    -- 当天本地时刻，不带时区；同日不交叠由应用校验（另见 database/README.md）。
    start_time time,
    end_time time,
    duration_min integer NOT NULL CHECK (duration_min BETWEEN 1 AND 1440),
    transport_note text NOT NULL DEFAULT '',
    evidence_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    UNIQUE (revision_id, activity_key),
    UNIQUE (revision_id, day_index, order_index),
    CONSTRAINT activities_time_order CHECK (start_time IS NULL OR end_time IS NULL OR end_time > start_time),
    -- attraction 必须绑定已核验地点。
    CONSTRAINT activities_attraction_has_poi CHECK (kind <> 'attraction' OR poi_id IS NOT NULL)
);

CREATE INDEX activities_revision_day ON activities (revision_id, day_index, order_index);

CREATE TABLE budget_items (
    id uuid PRIMARY KEY,
    revision_id uuid NOT NULL REFERENCES revisions (id) ON DELETE CASCADE,
    activity_id uuid REFERENCES activities (id) ON DELETE CASCADE,
    day_index integer NOT NULL CHECK (day_index BETWEEN 1 AND 5),
    category text NOT NULL CHECK (category IN ('transport', 'stay', 'food', 'ticket', 'other')),
    amount_fen bigint NOT NULL CHECK (amount_fen >= 0),
    basis text NOT NULL,
    source_snapshot jsonb,
    -- 市内交通按天单列，不挂具体活动。
    CONSTRAINT budget_transport_no_activity CHECK (category <> 'transport' OR activity_id IS NULL)
);

CREATE INDEX budget_items_revision ON budget_items (revision_id, day_index);

CREATE TABLE evidence (
    id uuid PRIMARY KEY,
    revision_id uuid NOT NULL REFERENCES revisions (id) ON DELETE CASCADE,
    activity_id uuid REFERENCES activities (id) ON DELETE CASCADE,
    chunk_id uuid REFERENCES chunks (id),
    poi_id uuid REFERENCES pois (id),
    source_type text NOT NULL CHECK (source_type IN ('guide', 'map', 'estimate')),
    -- 标题、片段、链接与核验信息的快照，保证历史依据不随知识库更新消失。
    snapshot jsonb NOT NULL,
    fetched_at timestamptz NOT NULL,
    CONSTRAINT evidence_source_ref CHECK (
        (source_type = 'guide' AND chunk_id IS NOT NULL)
        OR (source_type = 'map' AND poi_id IS NOT NULL)
        OR source_type = 'estimate'
    )
);

CREATE INDEX evidence_revision ON evidence (revision_id);
CREATE INDEX evidence_activity ON evidence (activity_id);

CREATE TABLE jobs (
    id uuid PRIMARY KEY,
    owner_user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    type text NOT NULL CHECK (type IN ('generate', 'edit', 'export')),
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
    input jsonb NOT NULL,
    result_ref uuid,
    -- 幂等：同账号、同接口、同键且摘要一致时复用同一任务。
    request_hash text NOT NULL,
    idempotency_key text NOT NULL,
    stage text NOT NULL DEFAULT 'queued',
    error_code text,
    attempt integer NOT NULL DEFAULT 0 CHECK (attempt >= 0),
    deadline_at timestamptz,
    heartbeat_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    UNIQUE (owner_user_id, type, idempotency_key)
);

-- Worker 领取：最早入队且未结束的任务。
CREATE INDEX jobs_claim ON jobs (created_at)
    WHERE status IN ('queued', 'running');
CREATE INDEX jobs_owner ON jobs (owner_user_id, created_at DESC);
-- 单账号同时只允许一个生成或修改任务（export 不受限）。
CREATE UNIQUE INDEX jobs_one_active_per_owner ON jobs (owner_user_id)
    WHERE status IN ('queued', 'running') AND type IN ('generate', 'edit');

CREATE TABLE exports (
    id uuid PRIMARY KEY,
    owner_user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    revision_id uuid NOT NULL REFERENCES revisions (id) ON DELETE CASCADE,
    format text NOT NULL CHECK (format IN ('markdown', 'pdf')),
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'ready', 'expired', 'failed')),
    -- 相对路径键，不存公网 URL，不暴露目录结构。
    storage_key text,
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX exports_itinerary ON exports (revision_id);
CREATE INDEX exports_owner ON exports (owner_user_id, created_at DESC);
CREATE INDEX exports_pending_cleanup ON exports (expires_at)
    WHERE status IN ('ready', 'expired');

-- 维护 updated_at：仅行程主记录需要，版本与明细不可变。
CREATE OR REPLACE FUNCTION touch_updated_at() RETURNS trigger AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER itineraries_touch_updated_at
    BEFORE UPDATE ON itineraries
    FOR EACH ROW EXECUTE FUNCTION touch_updated_at();

COMMIT;
