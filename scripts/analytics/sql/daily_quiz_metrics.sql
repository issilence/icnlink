SELECT
  COUNT(*) AS quiz_created,
  SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS quiz_success,
  SUM(CASE WHEN status IN ('failed', 'error') THEN 1 ELSE 0 END) AS quiz_failed,
  SUM(CASE WHEN status IN ('pending', 'pending_review', 'processing') THEN 1 ELSE 0 END) AS quiz_pending,
  COALESCE(ROUND(AVG(retry_count), 2), 0) AS quiz_avg_retry_count
FROM icandy_quiz_tasks
WHERE created_at >= %(start_dt)s
  AND created_at < %(end_dt)s;
