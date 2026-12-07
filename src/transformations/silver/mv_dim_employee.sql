-- SILVER · mv_dim_employee — employees WITHOUT personal data.
-- Data minimization: the source file contains names and dates of birth; they are never selected, so they are never
-- stored in any table. Employees are identified only by employee_id.
CREATE OR REFRESH MATERIALIZED VIEW mv_dim_employee (
  CONSTRAINT employee_id_present EXPECT (employee_id IS NOT NULL) ON VIOLATION DROP ROW
)
COMMENT 'SILVER dimension. Employees without PII (no name, no date of birth). Identified by employee_id only.'
AS SELECT
  '${applebees.brand}'        AS brand,
  Id                          AS employee_id,
  LocationId                  AS location_id,
  HomeLocationId              AS home_location_id,
  PrimaryJobID                AS primary_job_id,
  size(JobID)                 AS n_jobs,
  Deleted                     AS is_deleted,
  Borrowed                    AS is_borrowed,
  IsMinor                     AS is_minor,
  try_cast(HireDate AS DATE)  AS hire_date
FROM read_files('${applebees.dims_path}/employees/employees.json', format => 'json', multiLine => true);
