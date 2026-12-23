-- 0005 攻略城市种子（6 城语料，含已有厦门）
-- 背景：backend/data 提供北京、成都、大理、三亚、厦门、西安六份攻略，厦门已由 003 种下。
-- 城市码采用市级 adcode，已用高德行政区接口逐一核验（不是 citycode）：
--   北京 110000、成都 510100、大理 532900、三亚 460200、西安 610100、厦门 350200
-- enabled 只表示允许规划；has_local_guides 由 documents 派生。

BEGIN;

INSERT INTO cities (code, name, provider_city_code, enabled) VALUES
    ('110000', '北京市', '110000', true),
    ('510100', '成都市', '510100', true),
    ('532900', '大理白族自治州', '532900', true),
    ('460200', '三亚市', '460200', true),
    ('610100', '西安市', '610100', true)
ON CONFLICT (code) DO NOTHING;

COMMIT;
