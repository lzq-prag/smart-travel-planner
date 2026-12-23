-- 0002 账号与会话（F00）
-- 依赖：无。执行顺序在 0001 之后、0003 之前。
-- 语义：users 为账号主体；user_sessions 只保存令牌摘要，不保存明文令牌。

BEGIN;

CREATE TABLE users (
    id uuid PRIMARY KEY,
    username text NOT NULL,
    -- argon2id 哈希（不可用环境退化为 bcrypt cost>=12）；任何接口都不返回该字段。
    password_hash text NOT NULL,
    role text NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'maintainer')),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
    created_at timestamptz NOT NULL DEFAULT now(),
    last_login_at timestamptz,
    -- 用户名统一以小写形式存储，格式为 3—32 位字母、数字或下划线。
    CONSTRAINT users_username_format CHECK (username ~ '^[a-z0-9_]{3,32}$')
);

-- 大小写不敏感唯一：注册 aBc 与 abc 视为同一账号。
CREATE UNIQUE INDEX users_username_key ON users (username);

CREATE TABLE user_sessions (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    -- SHA-256(令牌)；令牌本体只在 Cookie 中。
    token_hash text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    CONSTRAINT user_sessions_token_key UNIQUE (token_hash),
    CONSTRAINT user_sessions_expiry CHECK (expires_at > created_at)
);

CREATE INDEX user_sessions_user ON user_sessions (user_id);
-- 鉴权查询只关心未撤销且未过期的会话。
CREATE INDEX user_sessions_live ON user_sessions (expires_at)
    WHERE revoked_at IS NULL;

COMMIT;
