SELECT
  COUNT(*) AS image_total,
  SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS image_success,
  SUM(CASE WHEN status IN ('failed', 'error') THEN 1 ELSE 0 END) AS image_failed,
  SUM(CASE WHEN status IN ('pending', 'processing') THEN 1 ELSE 0 END) AS image_pending,
  COALESCE(ROUND(AVG(retry_count), 2), 0) AS image_avg_retry_count
FROM icandy_image_tasks
WHERE created_at >= %(start_dt)s
  AND created_at < %(end_dt)s;
