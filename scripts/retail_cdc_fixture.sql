-- Optional synthetic input for an isolated retail demo, loaded before startup.
-- Offsets are immutable. Two events remove the same order intentionally.
CREATE TABLE demo_sales_events (
    event_id BIGINT PRIMARY KEY,
    sale_id BIGINT NOT NULL,
    amount DECIMAL(12,2),
    operation VARCHAR NOT NULL
);
INSERT INTO demo_sales_events VALUES
    (1,101,20.00,'I'),
    (2,102,35.00,'I'),
    (3,101,22.50,'U'),
    (4,102,NULL,'D'),
    (5,102,NULL,'D'),
    (6,103,40.00,'I');
