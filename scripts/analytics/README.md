# 最小可运行数据分析链路

## 文件说明

| 文件 | 用途 |
|------|------|
| `export_daily_metrics.py` | 主入口，读取 MySQL 输出 JSON/CSV |
| `sql/*.sql` | 固定 SELECT 模板，只读 |
| `README.md` | 本文件 |

## 运行方式

### 本地测试（推荐先跑通）
```bash
cd /home/ljs/code/icandy-auto-tools
python3 scripts/analytics/export_daily_metrics.py --date 2026-04-06
```

输出位置：
- JSON: `/home/ljs/.openclaw/workspace-ops/data/raw/daily_metrics_YYYY-MM-DD.json`
- CSV:  `/home/ljs/.openclaw/workspace-ops/data/raw/daily_metrics_YYYY-MM-DD.csv`
- Latest: `/home/ljs/.openclaw/workspace-ops/data/latest/daily_metrics_latest.json`

### 挂 cron（每日 06:05 跑 T-1）
```cron
5 6 * * * cd /home/ljs/code/icandy-auto-tools && /usr/bin/python3 scripts/analytics/export_daily_metrics.py --date $(date -d "yesterday" +\%F) >> /home/ljs/.openclaw/workspace-ops/logs/export_daily_metrics.log 2>&1
```

### 挂 cron（当天快照）
```cron
12 * * * * cd /home/ljs/code/icandy-auto-tools && /usr/bin/python3 scripts/analytics/export_daily_metrics.py --date $(date +\%F) >> /home/ljs/.openclaw/workspace-ops/logs/export_daily_metrics.log 2>&1
```

## 输出格式

### JSON 主文件
```json
{
  "biz_date": "2026-04-06",
  "generated_at": "2026-04-06T06:05:00+08:00",
  "source": "icandy-auto-tools.mysql.direct-read",
  "status": "success",
  "metrics": {
    "quiz_created": 120,
    "quiz_success": 98,
    "quiz_failed": 7,
    "quiz_pending": 15,
    "image_total": 83,
    "image_success": 78,
    "image_failed": 5,
    "tts_total": 41,
    "tts_success": 39,
    "tts_failed": 2
  },
  "dimensions": {
    "tts_by_voice": [{"voice": "default", "cnt": 30}],
    "tts_by_author": [{"author": "admin", "cnt": 25}]
  },
  "checks": {
    "db_connected": true,
    "sql_count": 5,
    "partial_failure": false
  }
}
```

### CSV 文件
便于人工核查，结构为长表：
```
section,name,value
metrics,quiz_created,120
metrics,quiz_success,98
...
dimensions,tts_by_voice,voice,default,cnt,30
```

## 依赖

项目 requirements.txt 已包含：
- PyMySQL==1.1.1
- python-dotenv==1.1.1

无需额外安装。

## 权限与风险

- 只读 SELECT，不写业务库
- 使用现有 `.env` 账密，无需新建只读用户
- 失败时 `latest` 文件会标记 `status: failed`，不会清空旧数据

## 扩展建议

如需增加新指标：
1. 在 `sql/` 下新增 `.sql` 文件
2. 在 `export_daily_metrics.py` 的 `build_payload()` 中调用 `query_one` 或 `query_all`
3. 合并到 `metrics` 或 `dimensions`

## 下一步

- [ ] 在目标主机验证脚本可运行
- [ ] 添加 cron job
- [ ] @ops 读取 `workspace-ops/data/latest/daily_metrics_latest.json` 生成日报
