SELECT
  author,
  COUNT(*) AS cnt
FROM icandy_tts_tasks
WHERE created_at >= %(start_dt)s
  AND created_at < %(end_dt)s
  AND is_deleted = 0
GROUP BY author
ORDER BY cnt DESC, author ASC
LIMIT 20;
