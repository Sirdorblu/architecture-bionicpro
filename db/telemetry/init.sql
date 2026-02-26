CREATE TABLE IF NOT EXISTS telemetry_events (
  id BIGSERIAL PRIMARY KEY,
  username TEXT NOT NULL,
  event_time TIMESTAMPTZ NOT NULL,
  signal_quality REAL NOT NULL
);

-- Генерим события "внутри последних ~20 часов", чтобы DAG за текущие сутки всегда нашёл данные
INSERT INTO telemetry_events (username, event_time, signal_quality)
SELECT
  u.username,
  now() - (random() * interval '20 hours'),
  (50 + random() * 50)::real
FROM (VALUES
  ('prothetic1'),
  ('prothetic2'),
  ('prothetic3')
) AS u(username),
generate_series(1, 200) gs
;
