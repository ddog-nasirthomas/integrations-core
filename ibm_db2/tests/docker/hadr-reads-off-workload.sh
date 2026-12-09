#!/bin/bash
# Continuous SQL traffic on the HADR primary. HADR log shipping replays it on the standby,
# which rejects client connections because reads on standby are disabled.
set -u

db2 connect to datadog >/dev/null
# SQL0601N (already exists) is expected when the environment is reused.
db2 "CREATE TABLE workload_orders (
    id INTEGER NOT NULL GENERATED ALWAYS AS IDENTITY,
    item VARCHAR(32) NOT NULL,
    qty INTEGER NOT NULL,
    PRIMARY KEY (id))"
db2 "CREATE INDEX workload_orders_item ON workload_orders (item)"
db2 connect reset >/dev/null

while true; do
    if db2 connect to datadog >/dev/null; then
        db2 +c "INSERT INTO workload_orders (item, qty) VALUES ('widget', 1), ('gadget', 2), ('gizmo', 3)"
        db2 +c "UPDATE workload_orders SET qty = qty + 1 WHERE item = 'gadget' AND MOD(id, 4) = 0"
        db2 +c "DELETE FROM workload_orders WHERE id < (SELECT MAX(id) - 300 FROM workload_orders)"
        db2 commit
        db2 "SELECT item, COUNT(*), SUM(qty) FROM workload_orders WHERE qty > 0 GROUP BY item WITH UR"
        db2 connect reset >/dev/null
    fi
    sleep 5
done
