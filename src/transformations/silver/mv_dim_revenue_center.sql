-- SILVER · mv_dim_revenue_center — sales channels (dine-in, to-go, online, delivery apps, catering).
CREATE OR REFRESH MATERIALIZED VIEW mv_dim_revenue_center (
  CONSTRAINT revenue_center_id_present EXPECT (revenue_center_id IS NOT NULL) ON VIOLATION DROP ROW
)
COMMENT 'SILVER dimension. Revenue centers grouped into a channel. Off-premise = TO_GO + ONLINE + THIRD_PARTY_DELIVERY + CATERING.'
AS SELECT
  '${applebees.brand}'  AS brand,
  Id    AS revenue_center_id,
  Name  AS revenue_center_name,
  CASE
    WHEN Name = 'In-Store'                        THEN 'DINE_IN'
    WHEN Name = 'To Go'                           THEN 'TO_GO'
    WHEN Name LIKE 'Online%' OR Name LIKE 'Olo%'  THEN 'ONLINE'
    WHEN Name = 'Catering'                        THEN 'CATERING'
    ELSE 'THIRD_PARTY_DELIVERY'
  END   AS channel
FROM read_files('${applebees.dims_path}/revenue_centers/revenueCenters.json', format => 'json', multiLine => true);
