// Account takeover demo: load script for Aura (Query / Browser).
// Graph: (Account)-[:HAS_EVENT]->(Event)-[:USED_DEVICE]->(Device)
//                                       -[:FROM_IP]->(IPAddress)
//                                       -[:TO_PAYEE]->(Payee)
// Event.timestamp is in hours from the start of a 30-day window (0..720, "now" = 720).
// Account.observationTime is the point FastPath embeds each account "as of".

// === PREVENT DUPLICATES ===
CREATE CONSTRAINT account_id_unique IF NOT EXISTS
FOR (a:Account) REQUIRE a.accountId IS UNIQUE;

CREATE CONSTRAINT event_id_unique IF NOT EXISTS
FOR (e:Event) REQUIRE e.eventId IS UNIQUE;

CREATE CONSTRAINT device_id_unique IF NOT EXISTS
FOR (d:Device) REQUIRE d.deviceId IS UNIQUE;

CREATE CONSTRAINT ip_address_unique IF NOT EXISTS
FOR (i:IPAddress) REQUIRE i.ipAddress IS UNIQUE;

CREATE CONSTRAINT payee_id_unique IF NOT EXISTS
FOR (p:Payee) REQUIRE p.payeeId IS UNIQUE;

// === 1. Load Accounts ===
// isTakeover and scenario are held-out ground truth for scoring the demo.
// Don't use them as inputs to the embedding.
LOAD CSV WITH HEADERS FROM 'https://raw.githubusercontent.com/neo4j-product-examples/aura-graph-analytics/refs/heads/account-takeover-fastpath/account_takeover/data/accounts.csv' AS row
MERGE (a:Account {accountId: row.accountId})
SET a.tenureDays = toInteger(row.tenureDays),
    a.segment = row.segment,
    a.observationTime = toFloat(row.observationTime),
    a.status = row.status,
    a.isTakeover = toInteger(row.isTakeover),
    a.scenario = row.scenario;

// === 2. Load Devices ===
// FastPath takes a single contextNodeLabel, so Device, IPAddress and Payee
// all carry a shared :Context label.
LOAD CSV WITH HEADERS FROM 'https://raw.githubusercontent.com/neo4j-product-examples/aura-graph-analytics/refs/heads/account-takeover-fastpath/account_takeover/data/devices.csv' AS row
MERGE (d:Device:Context {deviceId: row.deviceId})
SET d.deviceType = row.deviceType;

// === 3. Load IP addresses ===
LOAD CSV WITH HEADERS FROM 'https://raw.githubusercontent.com/neo4j-product-examples/aura-graph-analytics/refs/heads/account-takeover-fastpath/account_takeover/data/ip_addresses.csv' AS row
MERGE (i:IPAddress:Context {ipAddress: row.ipAddress});

// === 4. Load Payees ===
LOAD CSV WITH HEADERS FROM 'https://raw.githubusercontent.com/neo4j-product-examples/aura-graph-analytics/refs/heads/account-takeover-fastpath/account_takeover/data/payees.csv' AS row
MERGE (p:Payee:Context {payeeId: row.payeeId});

// === 5. Load Events and connect them to their Account ===
// eventTypeCode is the categorical property (0 login, 1 password reset, 2 payee added,
// 3 transfer, 4 profile change). features is the numeric vector:
// [log-scaled amount, sin(hour of day), cos(hour of day)].
LOAD CSV WITH HEADERS FROM 'https://raw.githubusercontent.com/neo4j-product-examples/aura-graph-analytics/refs/heads/account-takeover-fastpath/account_takeover/data/events.csv' AS row
MATCH (a:Account {accountId: row.accountId})
MERGE (e:Event {eventId: row.eventId})
SET e.eventType = row.eventType,
    e.eventTypeCode = toInteger(row.eventTypeCode),
    e.timestamp = toFloat(row.timestamp),
    e.amount = toFloat(row.amount),
    e.features = [toFloat(row.amountScaled), toFloat(row.hourSin), toFloat(row.hourCos)]
MERGE (a)-[:HAS_EVENT]->(e);

// === 6. Connect Events to Devices ===
LOAD CSV WITH HEADERS FROM 'https://raw.githubusercontent.com/neo4j-product-examples/aura-graph-analytics/refs/heads/account-takeover-fastpath/account_takeover/data/events.csv' AS row
MATCH (e:Event {eventId: row.eventId})
MATCH (d:Device {deviceId: row.deviceId})
MERGE (e)-[:USED_DEVICE]->(d);

// === 7. Connect Events to IP addresses ===
LOAD CSV WITH HEADERS FROM 'https://raw.githubusercontent.com/neo4j-product-examples/aura-graph-analytics/refs/heads/account-takeover-fastpath/account_takeover/data/events.csv' AS row
MATCH (e:Event {eventId: row.eventId})
MATCH (i:IPAddress {ipAddress: row.ipAddress})
MERGE (e)-[:FROM_IP]->(i);

// === 8. Connect payment events to Payees (empty payeeId = no payee) ===
LOAD CSV WITH HEADERS FROM 'https://raw.githubusercontent.com/neo4j-product-examples/aura-graph-analytics/refs/heads/account-takeover-fastpath/account_takeover/data/events.csv' AS row
WITH row WHERE row.payeeId IS NOT NULL AND row.payeeId <> ''
MATCH (e:Event {eventId: row.eventId})
MATCH (p:Payee {payeeId: row.payeeId})
MERGE (e)-[:TO_PAYEE]->(p);

// === SANITY CHECK (expect 2,000 accounts, 48,665 events) ===
MATCH (n) RETURN labels(n) AS labels, count(*) AS nodes ORDER BY nodes DESC;
