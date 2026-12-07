-- SILVER · mv_dim_location — restaurant locations (small reference file → MATERIALIZED VIEW: a full recompute is cheap).
CREATE OR REFRESH MATERIALIZED VIEW mv_dim_location (
  CONSTRAINT location_id_present EXPECT (location_id IS NOT NULL) ON VIOLATION DROP ROW
)
COMMENT 'SILVER dimension. Restaurant locations; is_closed = has a ClosedDate.'
AS SELECT
  '${applebees.brand}'            AS brand,
  Id                              AS location_id,
  Name                            AS location_name,
  try_cast(OpenDate AS DATE)      AS open_date,
  try_cast(ClosedDate AS DATE)    AS closed_date,
  ClosedDate IS NOT NULL          AS is_closed,
  TimeZoneName                    AS time_zone
FROM read_files('${applebees.dims_path}/locations/locations.json', format => 'json', multiLine => true);
