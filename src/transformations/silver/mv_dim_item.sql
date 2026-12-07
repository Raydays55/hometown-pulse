-- SILVER · mv_dim_item — menu item catalog.
CREATE OR REFRESH MATERIALIZED VIEW mv_dim_item (
  CONSTRAINT item_id_present EXPECT (item_id IS NOT NULL) ON VIOLATION DROP ROW
)
COMMENT 'SILVER dimension. Menu item catalog (16.7K items).'
AS SELECT
  '${applebees.brand}'  AS brand,
  Id                AS item_id,
  Name              AS item_name,
  Plu               AS item_plu,
  SalesCategoryId   AS sales_category_id
FROM read_files('${applebees.dims_path}/items/items.json', format => 'json', multiLine => true);
