CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  delivery_id TEXT NOT NULL UNIQUE,
  event_type TEXT NOT NULL,
  action TEXT NOT NULL,
  repo TEXT NOT NULL,
  pr_number INTEGER,
  review_id INTEGER,
  review_state TEXT,
  actor TEXT,
  merged INTEGER,
  conclusion TEXT,
  received_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_received_at
  ON events (received_at);
