CREATE TABLE stock (
    item_id VARCHAR(2048) PRIMARY KEY,
    quantity INT NOT NULL CHECK (quantity >= 0),
    initial_quantity INT NOT NULL CHECK (initial_quantity >= 0)
);
CREATE TABLE reservations (
    order_id UUID NOT NULL,
    reservation_generation INT NOT NULL CHECK (reservation_generation >= 0),
    item_id VARCHAR(2048) NOT NULL REFERENCES stock(item_id),
    quantity INT NOT NULL CHECK (quantity >= 1),
    status VARCHAR(16) NOT NULL CHECK (status IN ('RESERVED','RELEASED')),
    version INT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (order_id, reservation_generation)
);
INSERT INTO stock (item_id, quantity, initial_quantity) VALUES
    ('demo-item', 100, 100), ('premium-item', 25, 25), ('scarce-item', 0, 0);
