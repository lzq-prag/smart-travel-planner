-- 0006 补充一个无攻略对照城市：上饶市（361100，高德核验）
-- 用途：厦门已有攻略后，评测集需要一个仍无攻略的省外城市做对照（原 NG-02 用厦门）。
BEGIN;

INSERT INTO cities (code, name, provider_city_code, enabled) VALUES
    ('361100', '上饶市', '361100', true)
ON CONFLICT (code) DO NOTHING;

COMMIT;
