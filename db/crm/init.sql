CREATE TABLE IF NOT EXISTS customers (
  id SERIAL PRIMARY KEY,
  username TEXT UNIQUE NOT NULL,
  full_name TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO customers (username, full_name)
VALUES
  ('prothetic1', 'Prothetic One'),
  ('prothetic2', 'Prothetic Two'),
  ('prothetic3', 'Prothetic Three')
ON CONFLICT (username) DO NOTHING;
