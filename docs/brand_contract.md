# Brand contract: what a new brand needs

The pipeline was built on RMH (Applebee's) data, but nothing in the code is tied to one brand: the brand is a setting,
it is part of every table and every check key, and brand-specific rules live in one place. This page says what a new
brand (for example, Taco Bueno) must deliver and which settings change. **Same code, new settings.**

## 1. Files the brand delivers

Into the raw volume (`raw_volume_path`, today `/Volumes/workspace/applebees/raw`):

```
facts/brand=<code>/dt=YYYY-MM-DD/checks.json     one file per business day: a JSON array of checks
<dims folder>/locations/locations.json
<dims folder>/employees/employees.json
<dims folder>/items/items.json
<dims folder>/revenue_centers/revenueCenters.json
```

- `<code>` is a short lowercase brand code (`rmh` today). It becomes the `brand` column everywhere.
- `dt=` must be the business day of the file. The data-quality gate warns when a check's `BusinessDate` differs.
- The dims folder is the `dims_path` setting (today `raw/dimensions`, shared by RMH). A second brand gets its own
  folder, e.g. `raw/dimensions/brand=<code>`.

### Fields in `checks.json` (the data contract)
The bronze table reads the files with an explicit schema (`src/transformations/bronze/st_bronze_checks.py`). A field
that does not fit the type lands in `_rescued_data` and fails a CRITICAL data-quality rule.

| Level | Fields |
|---|---|
| Check | `Id`, `LocationId`, `BusinessDate`, `OpenTime`, `CloseTime` (`yyyy-MM-ddTHH:mm`, local time), `TableName`, `TrafficCount`, `ServiceCharge`, `LoyaltyId`, `RevenueCenterId` |
| `Tax[]` | `TaxCategoryId`, `TaxCategoryName`, `Amount` |
| `Discounts[]` (check and inside each item) | `DiscountId`, `DiscountName`, `Amount`, `EmployeeId` (applied it), `ManagerId` (approved it; 0 = none) |
| `Payments[]` | `PaymentCategoryId`, `PayCatName`, `Amount` (includes the tip), `Gratuity` (tip, stored negative), `EmployeeId`, `IsCreditCard`, `IsGiftCard`, `IsGiftCert`, … |
| `ItemsSold[]` | `ItemId`, `ItemName`, `ItemPLU`, `Quantity`, `GrossPrice` (line total), `SoldPrice`, `EmployeeId`, `OrderTime`, `ItemMajorCatId/Name`, `ItemSubCatId/Name`, `Seat`, `Sequence`, `ParentSequence`, `Discounts[]` |
| `Voids[]` | `ItemId`, `ItemName`, `Quantity`, `Amount`, `EmployeeId`, `ManagerId`, `VoidCategoryId`, `VoidCategoryName` |

If a new brand's POS uses other field names, it maps them in bronze (a new brand schema), and silver stays the same.

### Fields used from the reference files
| File | Fields |
|---|---|
| locations | `Id`, `Name`, `OpenDate`, `ClosedDate`, `TimeZoneName` |
| employees | `Id`, `LocationId`, `HomeLocationId`, `PrimaryJobID`, `JobID[]`, `Deleted`, `Borrowed`, `IsMinor`, `HireDate` (names and birth dates are never read) |
| items | `Id`, `Name`, `Plu`, `SalesCategoryId` |
| revenue centers | `Id`, `Name` |

Payment, void, tax, discount and item categories need no file: their lookup tables (`mv_dim_*_category`,
`mv_dim_discount`) are built from the names that arrive on the checks.

## 2. Settings that change (in `databricks.yml`)

| Setting | What it is | RMH value |
|---|---|---|
| `brand` | Brand code; picks the files, fills the `brand` column, picks the discount rules | `rmh` |
| `schema` | Schema for the brand's tables (per target) | `applebees_prod` |
| `facts_path` | Built from `raw_volume_path` and `brand`, nothing to type | `…/facts/brand=rmh` |
| `dims_path` | The brand's reference-file folder | `…/raw/dimensions` |

## 3. Rules that change (in `src/common`)

| Rule | Where | What to add |
|---|---|---|
| Discount categories (who decides the discount) | `src/common/discount_rules.py` → `RULES_BY_BRAND` | The brand's rule table. A brand without one stops the pipeline with a clear error (unit-tested), instead of classifying everything as `OTHER` |

Two small mappings still carry RMH names and should be reviewed with the new brand's data:
- the payment group `CASE` in `st_payments.py` (names of third-party delivery apps)
- the channel `CASE` in `mv_dim_revenue_center.sql` (revenue center names)

The data-quality rules `payment_group_recognized` and `discount_category_recognized` count what is not recognized, so
gaps show up in the first run.

## 4. Known limit today
Gold joins the reference tables on their ids only (for example `location_id`), not on `brand` + id. Until gold joins
include the brand, **run each brand in its own schema** (one deployment per brand, set by `schema` and `brand`).
Silver is already brand-safe: every key starts with the brand.

## 5. Onboarding checklist
1. Brand drops its files as in section 1.
2. Add its discount rule table to `RULES_BY_BRAND`; run `pytest`.
3. Set `brand`, `schema` and `dims_path` for a new target, then `databricks bundle validate`.
4. Deploy to dev (1 week of data), run the pipeline, read the data-quality report (unrecognized payments and
   discounts, category ids with several names).
5. Deploy to prod.
