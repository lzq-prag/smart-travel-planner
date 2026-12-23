-- 0003 地点目录（POI）与城市种子数据
-- 依赖：0001（cities）。执行顺序在 0001 之后、0004 之前。
-- 语义：pois 保存经核验的地图地点；同一供应商的地点标识唯一。

BEGIN;

CREATE TABLE pois (
    id uuid PRIMARY KEY,
    provider text NOT NULL,
    provider_poi_id text NOT NULL,
    city_code varchar(6) NOT NULL REFERENCES cities (code),
    name text NOT NULL,
    address text NOT NULL DEFAULT '',
    lng numeric(9, 6) NOT NULL CHECK (lng BETWEEN -180 AND 180),
    lat numeric(9, 6) NOT NULL CHECK (lat BETWEEN -90 AND 90),
    coord_system text NOT NULL DEFAULT 'GCJ02' CHECK (coord_system IN ('GCJ02', 'WGS84', 'BD09')),
    fetched_at timestamptz NOT NULL,
    UNIQUE (provider, provider_poi_id)
);

CREATE INDEX pois_city ON pois (city_code);
CREATE INDEX pois_name ON pois (city_code, name);

-- 种子城市：福州建设本地攻略库；其余城市无本地攻略，走地图候选分支（F03）。
-- enabled 只表示允许规划，不代表有本地攻略；has_local_guides 由 documents 派生。
-- 这里的城市集合与 evaluation/planning_cases.jsonl 的 10 个无攻略样例保持一致，
-- 保证评测集可以直接执行；新增城市时同步补种子与样例。
INSERT INTO cities (code, name, provider_city_code, enabled) VALUES
    ('350100', '福州市', '350100', true),
    ('350500', '泉州市', '350500', true),
    ('350200', '厦门市', '350200', true),
    ('350600', '漳州市', '350600', true),
    ('350300', '莆田市', '350300', true),
    ('350800', '龙岩市', '350800', true),
    ('350400', '三明市', '350400', true),
    ('350900', '宁德市', '350900', true),
    ('350700', '南平市', '350700', true),
    ('360100', '南昌市', '360100', true),
    ('360700', '赣州市', '360700', true)
ON CONFLICT (code) DO NOTHING;

COMMIT;
