#!/usr/bin/env python3
"""导出 icandy 每日聚合指标到 workspace-ops。

设计原则：
1. 只读 SELECT，不写业务库
2. 优先输出 JSON，同时兼容 CSV 审核
3. latest 文件使用原子替换，避免 ops 读取半文件
4. 默认读取项目 src/config/.env 中的现有数据库账密
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pymysql
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]
DEFAULT_ENV_PATH = BASE_DIR / "src" / "config" / ".env"
DEFAULT_RAW_OUTDIR = Path("/home/ljs/.openclaw/workspace-ops/data/raw")
DEFAULT_LATEST_OUTDIR = Path("/home/ljs/.openclaw/workspace-ops/data/latest")
SQL_DIR = Path(__file__).resolve().parent / "sql"


@dataclass
class DBConfig:
    host: str
    port: int
    user: str
    password: str
    database: str
    charset: str = "utf8mb4"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Export daily icandy metrics to workspace-ops")
    parser.add_argument("--date", dest="biz_date", default=None, help="业务日期，格式 YYYY-MM-DD，默认今天")
    parser.add_argument("--env-path", default=str(DEFAULT_ENV_PATH), help=".env 文件路径")
    parser.add_argument("--raw-outdir", default=str(DEFAULT_RAW_OUTDIR), help="原始导出目录")
    parser.add_argument("--latest-outdir", default=str(DEFAULT_LATEST_OUTDIR), help="latest 快照目录")
    parser.add_argument("--json-only", action="store_true", help="仅输出 JSON，不生成 CSV")
    return parser.parse_args()


def resolve_biz_date(raw: str | None) -> date:
    if not raw:
        return datetime.now().date()
    return datetime.strptime(raw, "%Y-%m-%d").date()


def load_env(env_path: str) -> None:
    path = Path(env_path).expanduser()
    if not path.exists():
        raise FileNotFoundError(f"env file not found: {path}")
    load_dotenv(path, override=False)


def build_db_config() -> DBConfig:
    return DBConfig(
        host=os.getenv("MYSQL_HOST", "localhost"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        user=os.getenv("MYSQL_USER", "root"),
        password=os.getenv("MYSQL_PASSWORD", ""),
        database=os.getenv("MYSQL_DB", "icnlink"),
        charset=os.getenv("MYSQL_CHARSET", "utf8mb4"),
    )


def get_conn(cfg: DBConfig) -> pymysql.Connection:
    return pymysql.connect(
        host=cfg.host,
        port=cfg.port,
        user=cfg.user,
        password=cfg.password,
        database=cfg.database,
        charset=cfg.charset,
        cursorclass=pymysql.cursors.DictCursor,
        read_timeout=20,
        write_timeout=20,
        connect_timeout=10,
        autocommit=True,
    )


def load_sql(name: str) -> str:
    return (SQL_DIR / name).read_text(encoding="utf-8")


def query_one(conn: pymysql.Connection, sql_name: str, params: dict[str, Any]) -> dict[str, Any]:
    sql = load_sql(sql_name)
    with conn.cursor() as cursor:
        cursor.execute(sql, params)
        row = cursor.fetchone() or {}
    return normalize_row(row)


def query_all(conn: pymysql.Connection, sql_name: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    sql = load_sql(sql_name)
    with conn.cursor() as cursor:
        cursor.execute(sql, params)
        rows = cursor.fetchall() or []
    return [normalize_row(row) for row in rows]


def normalize_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    return {key: normalize_value(value) for key, value in row.items()}


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    write_json(tmp_path, payload)
    tmp_path.replace(path)


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fieldnames: list[str] = []
    for row in rows:
        for key in row.keys():
            if key not in fieldnames:
                fieldnames.append(key)

    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames or ["section"])
        writer.writeheader()
        if rows:
            writer.writerows(rows)
        else:
            writer.writerow({"section": "no_data"})


def flatten_for_csv(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    metrics = payload.get("metrics", {})
    for key, value in metrics.items():
        rows.append({"section": "metrics", "name": key, "value": value})

    for section, items in payload.get("dimensions", {}).items():
        for item in items:
            row = {"section": section}
            row.update(item)
            rows.append(row)

    checks = payload.get("checks", {})
    for key, value in checks.items():
        rows.append({"section": "checks", "name": key, "value": value})

    return rows


def build_payload(conn: pymysql.Connection, biz_date: date) -> dict[str, Any]:
    start_dt = datetime.combine(biz_date, time.min)
    end_dt = start_dt + timedelta(days=1)
    params = {
        "start_dt": start_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "end_dt": end_dt.strftime("%Y-%m-%d %H:%M:%S"),
    }

    partial_failure = False
    metrics: dict[str, Any] = {}
    dimensions: dict[str, Any] = {}
    errors: list[dict[str, str]] = []

    def safe_query_one(sql_name: str) -> dict[str, Any]:
        nonlocal partial_failure
        try:
            return query_one(conn, sql_name, params)
        except Exception as exc:
            partial_failure = True
            errors.append({"sql": sql_name, "error": str(exc)})
            return {}

    def safe_query_all(sql_name: str) -> list[dict[str, Any]]:
        nonlocal partial_failure
        try:
            return query_all(conn, sql_name, params)
        except Exception as exc:
            partial_failure = True
            errors.append({"sql": sql_name, "error": str(exc)})
            return []

    quiz_metrics = safe_query_one("daily_quiz_metrics.sql")
    image_metrics = safe_query_one("daily_image_metrics.sql")
    tts_metrics = safe_query_one("daily_tts_metrics.sql")
    session_metrics = safe_query_one("daily_session_metrics.sql")

    for source in (quiz_metrics, image_metrics, tts_metrics, session_metrics):
        for key, value in source.items():
            if key != "biz_date":
                metrics[key] = value

    dimensions["tts_by_voice"] = safe_query_all("daily_tts_by_voice.sql")
    dimensions["tts_by_author"] = safe_query_all("daily_tts_by_author.sql")
    dimensions["session_top_quiz"] = safe_query_all("daily_session_top_quiz.sql")
    dimensions["session_hourly"] = safe_query_all("daily_session_hourly.sql")

    return {
        "biz_date": biz_date.isoformat(),
        "generated_at": datetime.now().astimezone().isoformat(),
        "source": "icandy-auto-tools.mysql.direct-read",
        "status": "success" if metrics else "failed",
        "metrics": metrics,
        "dimensions": dimensions,
        "checks": {
            "db_connected": True,
            "sql_count": 8,
            "partial_failure": partial_failure,
        },
        "errors": errors,
    }


def main() -> int:
    args = parse_args()
    biz_date = resolve_biz_date(args.biz_date)
    raw_outdir = Path(args.raw_outdir).expanduser()
    latest_outdir = Path(args.latest_outdir).expanduser()
    ensure_dir(raw_outdir)
    ensure_dir(latest_outdir)

    try:
        load_env(args.env_path)
        db_cfg = build_db_config()
        with get_conn(db_cfg) as conn:
            payload = build_payload(conn, biz_date)
    except Exception as exc:
        error_payload = {
            "biz_date": biz_date.isoformat(),
            "generated_at": datetime.now().astimezone().isoformat(),
            "source": "icandy-auto-tools.mysql.direct-read",
            "status": "failed",
            "error": str(exc),
        }
        latest_path = latest_outdir / "daily_metrics_latest.json"
        atomic_write_json(latest_path, error_payload)
        print(json.dumps(error_payload, ensure_ascii=False), file=sys.stderr)
        return 1

    json_path = raw_outdir / f"daily_metrics_{biz_date.isoformat()}.json"
    latest_path = latest_outdir / "daily_metrics_latest.json"
    write_json(json_path, payload)
    atomic_write_json(latest_path, payload)

    if not args.json_only:
        csv_path = raw_outdir / f"daily_metrics_{biz_date.isoformat()}.csv"
        write_csv(csv_path, flatten_for_csv(payload))

    print(json.dumps({
        "status": "ok",
        "biz_date": biz_date.isoformat(),
        "json": str(json_path),
        "latest": str(latest_path),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
