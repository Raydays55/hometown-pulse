-- SILVER · mv_dim_void_category — lookup table: one row per void reason id (SERVER ERR, NOT RECVD, 86'D...).
-- Built from st_voids (the source has no category file). void_reason is the normalized name used by gold;
-- void_reason_raw is the POS's most frequent spelling; n_name_variants > 1 shows an id spelled more than one way.
CREATE OR REFRESH MATERIALIZED VIEW mv_dim_void_category (
  CONSTRAINT void_category_id_present EXPECT (void_category_id IS NOT NULL) ON VIOLATION DROP ROW
)
COMMENT 'SILVER dimension (lookup). One row per (brand, void_category_id). Joins st_voids.void_category_id.'
AS
WITH spellings AS (
  SELECT brand, void_category_id, void_reason, void_reason_raw, count(*) AS n
  FROM st_voids
  GROUP BY ALL
)
SELECT
  brand,
  void_category_id,
  top.void_reason,
  top.void_reason_raw,
  n_name_variants,
  n_voids
FROM (
  SELECT brand, void_category_id,
         max_by(named_struct('void_reason', void_reason, 'void_reason_raw', void_reason_raw), n) AS top,
         count(DISTINCT void_reason_raw) AS n_name_variants,
         sum(n)                          AS n_voids
  FROM spellings
  GROUP BY brand, void_category_id
);
