SELECT
  COUNT(*) AS tts_total,
  SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS tts_success,
  SUM(CASE WHEN status IN ('failed', 'error') THEN 1 ELSE 0 END) AS tts_failed,
  SUM(CASE WHEN status IN ('pending', 'processing') THEN 1 ELSE 0 END) AS tts_pending,
  COALESCE(ROUND(AVG(duration_sec), 2), 0) AS tts_avg_duration_sec,
  COALESCE(ROUND(AVG(generate_time_sec), 2), 0) AS tts_avg_generate_time_sec
FROM icandy_tts_tasks
WHERE created_at >= %(start_dt)s
  AND created_at < %(end_dt)s
  AND is_deleted = 0;
