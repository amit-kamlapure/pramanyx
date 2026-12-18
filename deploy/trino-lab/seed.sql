-- Run once on an empty, disposable volume. Two million synthetic fact rows per format.
CREATE SCHEMA iceberg.retail;
CREATE SCHEMA delta.retail;
CREATE TABLE iceberg.retail.orders
WITH (format = 'PARQUET', partitioning = ARRAY['shard']) AS
SELECT n AS order_id, CAST(1 + n % 10 AS DECIMAL(12,2)) AS amount,
       CAST(n % 32 AS INTEGER) AS shard
FROM (SELECT a * 1000 + b AS n FROM UNNEST(sequence(0, 1999)) a(a)
      CROSS JOIN UNNEST(sequence(0, 999)) b(b));
CREATE TABLE delta.retail.orders
WITH (partitioned_by = ARRAY['shard']) AS SELECT * FROM iceberg.retail.orders;
