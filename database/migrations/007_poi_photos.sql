-- 0007 地点图片：保存高德 place/detail 返回的图片 URL，供行程详情展示。
-- 依赖：0003（pois）。执行顺序在 0003 之后；本机只执行一次。

BEGIN;

ALTER TABLE pois ADD COLUMN photos jsonb NOT NULL DEFAULT '[]'::jsonb;

COMMIT;
