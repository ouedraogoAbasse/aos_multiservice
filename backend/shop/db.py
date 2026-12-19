"""Petits utilitaires SQL bruts (SQLite). Les requêtes utilisent `?` comme paramètre et peuvent contenir `%`."""
from datetime import datetime

from django.db import connection, transaction


def _sql(sql):
    return sql.replace("%", "%%").replace("?", "%s")


def _val(v):
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, str) and len(v) > 19 and v[4:5] == "-" and v[10:11] in (" ", "T") and v[13:14] == ":" and v[19:20] == ".":
        return v[:19]          # "2026-01-01 10:00:00.123456" -> "2026-01-01 10:00:00"
    return v


def _params(params):
    return [None if p is None else (int(p) if isinstance(p, bool) else p) for p in (params or [])]


def query(sql, params=None):
    with connection.cursor() as c:
        c.execute(_sql(sql), _params(params))
        cols = [d[0] for d in c.description]
        return [{k: _val(v) for k, v in zip(cols, row)} for row in c.fetchall()]


def query_one(sql, params=None):
    rows = query(sql, params)
    return rows[0] if rows else None


def scalar(sql, params=None, default=0):
    with connection.cursor() as c:
        c.execute(_sql(sql), _params(params))
        row = c.fetchone()
    return default if not row or row[0] is None else row[0]


class Result:
    def __init__(self, insert_id, affected):
        self.insert_id, self.affected = insert_id, affected


def execute(sql, params=None):
    with connection.cursor() as c:
        c.execute(_sql(sql), _params(params))
        return Result(c.lastrowid, c.rowcount)


atomic = transaction.atomic
