-- 每日答题 session 核心指标
SELECT
  COUNT(*) AS session_total,
  SUM(CASE WHEN submit_time IS NOT NULL THEN 1 ELSE 0 END) AS session_submitted,
  SUM(CASE WHEN submit_time IS NULL THEN 1 ELSE 0 END) AS session_not_submitted,
  COALESCE(ROUND(100.0 * SUM(CASE WHEN submit_time IS NOT NULL THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0), 2), 0) AS submit_rate,
  COUNT(DISTINCT quiz_no) AS active_quiz_count,
  COALESCE(ROUND(AVG(answer_duration), 2), 0) AS avg_answer_duration_ms,
  COALESCE(ROUND(AVG(score_duration), 2), 0) AS avg_score_duration_ms
FROM ks_quiz_session
WHERE start_time >= %(start_dt)s
  AND start_time < %(end_dt)s
  AND deleted = 0;
