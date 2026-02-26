CREATE DATABASE IF NOT EXISTS reports;

CREATE TABLE IF NOT EXISTS reports.mart_user_daily (
  username String,
  email String,
  day Date,
  events UInt32,
  avg_signal_quality Float32,
  updated_at DateTime
)
ENGINE = ReplacingMergeTree(updated_at)
PARTITION BY toYYYYMM(day)
ORDER BY (username, day);
