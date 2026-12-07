-- SILVER · mv_dim_item_category — lookup table: one row per item subcategory, with its major category
-- (e.g. subcategory "Burgers" → major category "Food"). Built from st_item_sales (the source has no category file);
-- n_name_variants > 1 shows a subcategory id that came with more than one (subcategory, major category) naming.
CREATE OR REFRESH MATERIALIZED VIEW mv_dim_item_category (
  CONSTRAINT sub_category_id_present EXPECT (sub_category_id IS NOT NULL) ON VIOLATION DROP ROW
)
COMMENT 'SILVER dimension (lookup). One row per (brand, sub_category_id) with its major category. Joins st_item_sales.sub_category_id.'
AS
WITH spellings AS (
  SELECT brand, sub_category_id, sub_category, major_category_id, major_category, count(*) AS n
  FROM st_item_sales
  GROUP BY ALL
)
SELECT
  brand,
  sub_category_id,
  top.sub_category,
  top.major_category_id,
  top.major_category,
  n_name_variants,
  n_item_lines
FROM (
  SELECT brand, sub_category_id,
         max_by(named_struct('sub_category', sub_category, 'major_category_id', major_category_id,
                             'major_category', major_category), n) AS top,
         count(DISTINCT sub_category, major_category_id, major_category) AS n_name_variants,
         sum(n)                                                          AS n_item_lines
  FROM spellings
  GROUP BY brand, sub_category_id
);
