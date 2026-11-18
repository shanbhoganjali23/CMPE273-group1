CREATE TABLE stock (
    item_id VARCHAR(2048) PRIMARY KEY,
    quantity INT NOT NULL CHECK (quantity >= 0),
    initial_quantity INT NOT NULL CHECK (initial_quantity >= 0)
);

CREATE TABLE reservations (
    order_id UUID NOT NULL,
    reservation_generation INT NOT NULL CHECK (reservation_generation >= 0),
    item_id VARCHAR(2048) NOT NULL,
    quantity INT NOT NULL CHECK (quantity >= 1),
    status VARCHAR(16) NOT NULL,
    version INT NOT NULL,
    PRIMARY KEY (order_id, reservation_generation)
);

CREATE TABLE idempotency (
    operation VARCHAR(64) NOT NULL,
    idem_key VARCHAR(128) NOT NULL,
    payload_hash CHAR(64) NOT NULL,
    status_code INT NOT NULL,
    response_body TEXT NOT NULL,
    PRIMARY KEY (operation, idem_key)
);

INSERT INTO stock (item_id, quantity, initial_quantity) VALUES
    ('demo-item', 100, 100),
    ('scarce-item', 0, 0);
