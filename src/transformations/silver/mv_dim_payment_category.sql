-- SILVER · mv_dim_payment_category — lookup table: one row per payment category (Cash, Visa, DoorDash...).
-- The source has no category file: names arrive repeated on every payment, so the lookup is built from st_payments.
-- The most frequent spelling of each id wins; n_name_variants > 1 shows an id the POS spelled more than one way.
CREATE OR REFRESH MATERIALIZED VIEW mv_dim_payment_category (
  CONSTRAINT payment_category_id_present EXPECT (payment_category_id IS NOT NULL) ON VIOLATION DROP ROW
)
COMMENT 'SILVER dimension (lookup). One row per (brand, payment_category_id). Joins st_payments.payment_category_id.'
AS
WITH spellings AS (
  SELECT brand, payment_category_id, pay_category, payment_group, is_credit_card, is_gift_card, count(*) AS n
  FROM st_payments
  GROUP BY ALL
)
SELECT
  brand,
  payment_category_id,
  top.pay_category,
  top.payment_group,
  top.is_credit_card,
  top.is_gift_card,
  n_name_variants,
  n_payments
FROM (
  SELECT brand, payment_category_id,
         max_by(named_struct('pay_category', pay_category, 'payment_group', payment_group,
                             'is_credit_card', is_credit_card, 'is_gift_card', is_gift_card), n) AS top,
         count(DISTINCT pay_category) AS n_name_variants,
         sum(n)                       AS n_payments
  FROM spellings
  GROUP BY brand, payment_category_id
);
