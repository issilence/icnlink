-- 每日答题 Top 题目（按 session 数降序）
SELECT
  q.quiz_no,
  q.quiz_name,
  q.quiz_type,
  COUNT(s.session_id) AS session_cnt,
  SUM(CASE WHEN s.submit_time IS NOT NULL THEN 1 ELSE 0 END) AS submitted_cnt,
  COALESCE(ROUND(100.0 * SUM(CASE WHEN s.submit_time IS NOT NULL THEN 1 ELSE 0 END) / NULLIF(COUNT(s.session_id), 0), 2), 0) AS submit_rate
FROM ks_quiz_session s
JOIN ks_quiz q ON s.quiz_no = q.quiz_no
WHERE s.start_time >= %(start_dt)s
  AND s.start_time < %(end_dt)s
  AND s.deleted = 0
GROUP BY q.quiz_no, q.quiz_name, q.quiz_type
ORDER BY session_cnt DESC
LIMIT 10;
