"""익명 실험 로그 저장.

DATABASE_URL 이 있으면 Postgres 에, 없으면 data/events.jsonl 파일에 쌓는다.
Render 웹 서비스의 디스크는 재배포 때 지워지므로 배포 환경에서는 DATABASE_URL 을 권장한다.
"""

import datetime
import json
import os
import threading

DATABASE_URL = os.environ.get("DATABASE_URL")
_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "events.jsonl")
_lock = threading.Lock()
_table_ready = False


def _connect():
    import psycopg

    global _table_ready
    conn = psycopg.connect(DATABASE_URL, autocommit=True)
    if not _table_ready:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS events ("
            "id BIGSERIAL PRIMARY KEY, ts TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "sid TEXT NOT NULL, kind TEXT NOT NULL, payload JSONB NOT NULL)"
        )
        _table_ready = True
    return conn


def log(sid: str, kind: str, payload: dict) -> None:
    """로그 실패가 게임을 멈추면 안 되므로 예외는 출력만 하고 삼킨다."""
    try:
        if DATABASE_URL:
            with _connect() as conn:
                conn.execute(
                    "INSERT INTO events (sid, kind, payload) VALUES (%s, %s, %s::jsonb)",
                    (sid, kind, json.dumps(payload, ensure_ascii=False)),
                )
            return
        row = {
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "sid": sid,
            "kind": kind,
            "payload": payload,
        }
        with _lock:
            os.makedirs(os.path.dirname(_FILE), exist_ok=True)
            with open(_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception as exc:
        print(f"[store] log failed: {type(exc).__name__}: {exc}", flush=True)


def recent(limit: int = 2000) -> list[dict]:
    if DATABASE_URL:
        with _connect() as conn:
            rows = conn.execute(
                "SELECT ts, sid, kind, payload FROM events ORDER BY id DESC LIMIT %s", (limit,)
            ).fetchall()
        return [
            {"ts": ts.isoformat(), "sid": sid, "kind": kind, "payload": payload}
            for ts, sid, kind, payload in reversed(rows)
        ]
    if not os.path.exists(_FILE):
        return []
    with _lock, open(_FILE, encoding="utf-8") as f:
        lines = f.readlines()[-limit:]
    return [json.loads(line) for line in lines if line.strip()]
