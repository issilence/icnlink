-- 每日答题时段分布
SELECT
  HOUR(start_time) AS hour_of_day,
  COUNT(*) AS session_cnt,
  SUM(CASE WHEN submit_time IS NOT NULL THEN 1 ELSE 0 END) AS submitted_cnt
FROM ks_quiz_session
WHERE start_time >= %(start_dt)s
  AND start_time < %(end_dt)s
  AND deleted = 0
GROUP BY HOUR(start_time)
ORDER BY hour_of_day;
