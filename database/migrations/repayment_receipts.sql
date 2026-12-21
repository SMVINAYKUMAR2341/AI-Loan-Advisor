CREATE TABLE IF NOT EXISTS repayment_receipts (
    customer_id uuid NOT NULL REFERENCES users(id),
    request_key varchar(140) NOT NULL,
    repayment_id uuid NOT NULL UNIQUE REFERENCES repayments(id),
    payment_reference varchar(100) NOT NULL,
    supplied_reference varchar(100),
    PRIMARY KEY (customer_id, request_key),
    UNIQUE (customer_id, payment_reference)
);
