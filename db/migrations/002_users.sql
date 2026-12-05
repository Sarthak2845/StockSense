CREATE TABLE IF NOT EXISTS dashboard_users (
  username TEXT PRIMARY KEY,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL UNIQUE CHECK (role IN ('owner', 'staff'))
);
