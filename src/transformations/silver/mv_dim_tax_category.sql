-- SILVER · mv_dim_tax_category — lookup table: one row per tax category (food tax, liquor tax...).
-- Built from st_taxes (the source has no category file); n_name_variants > 1 shows an id spelled more than one way.
CREATE OR REFRESH MATERIALIZED VIEW mv_dim_tax_category (
  CONSTRAINT tax_category_id_present EXPECT (tax_category_id IS NOT NULL) ON VIOLATION DROP ROW
)
COMMENT 'SILVER dimension (lookup). One row per (brand, tax_category_id). Joins st_taxes.tax_category_id.'
AS
WITH spellings AS (
  SELECT brand, tax_category_id, tax_category, count(*) AS n
  FROM st_taxes
  GROUP BY ALL
)
SELECT
  brand,
  tax_category_id,
  max_by(tax_category, n)       AS tax_category,
  count(DISTINCT tax_category)  AS n_name_variants,
  sum(n)                        AS n_tax_lines
FROM spellings
GROUP BY brand, tax_category_id;
