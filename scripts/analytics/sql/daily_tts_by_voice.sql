SELECT
  voice,
  COUNT(*) AS cnt
FROM icandy_tts_tasks
WHERE created_at >= %(start_dt)s
  AND created_at < %(end_dt)s
  AND is_deleted = 0
GROUP BY voice
ORDER BY cnt DESC, voice ASC
LIMIT 20;
