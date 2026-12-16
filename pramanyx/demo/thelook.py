"""Deterministic synthetic subset of the thelook schema used by our retail evals."""
from __future__ import annotations


def seed_thelook(conn) -> None:
    """For a newly created Fixture DB only. Keep the main scenario independent."""
    conn.execute("""
        CREATE SCHEMA thelook;
        CREATE TABLE thelook.users AS
        SELECT i AS id, 'Shopper ' || i AS first_name,
               CASE WHEN i % 3 = 0 THEN 'France' ELSE 'United States' END AS country,
               DATE '2025-01-01' + i::INT AS created_at
        FROM range(1, 101) u(i);
        CREATE TABLE thelook.products AS
        SELECT i AS id, 'Item ' || i AS name,
               CASE WHEN i % 2 = 0 THEN 'Jeans' ELSE 'Tops' END AS category,
               (10 + i)::DECIMAL(12,2) AS retail_price, (5 + i / 2)::DECIMAL(12,2) AS cost
        FROM range(1, 51) p(i);
        CREATE TABLE thelook.orders AS
        WITH placed AS (
            SELECT i AS order_id, (i - 1) % 100 + 1 AS user_id,
                   CASE WHEN i % 10 = 0 THEN 'Cancelled' WHEN i % 10 = 1 THEN 'Returned'
                        ELSE 'Complete' END AS status,
                   TIMESTAMP '2026-01-01' + i * INTERVAL '1 hour' AS created_at,
                   1 + (i % 3) AS num_of_item
            FROM range(1, 301) o(i)
        )
        SELECT *, CASE WHEN status <> 'Cancelled' THEN created_at + INTERVAL '1 day' END AS shipped_at,
                  CASE WHEN status <> 'Cancelled' THEN created_at + INTERVAL '3 days' END AS delivered_at,
                  CASE WHEN status = 'Returned' THEN created_at + INTERVAL '5 days' END AS returned_at
        FROM placed;
        CREATE TABLE thelook.order_items AS
        SELECT (o.order_id - 1) * 3 + item AS id, o.order_id, o.user_id,
               p.id AS product_id, o.status, o.created_at, o.shipped_at, o.delivered_at, o.returned_at,
               p.retail_price AS sale_price
        FROM thelook.orders o CROSS JOIN range(1, 4) l(item)
        JOIN thelook.products p ON p.id = (o.order_id + item - 2) % 50 + 1
        WHERE item <= o.num_of_item;
    """)
