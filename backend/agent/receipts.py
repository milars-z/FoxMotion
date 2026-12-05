import hashlib
import json
from typing import Annotated

from fastapi import Header, HTTPException

Key = Annotated[
    str,
    Header(
        alias="Idempotency-Key",
        min_length=1,
        max_length=160,
        pattern=r"^[A-Za-z0-9._:/-]+$",
    ),
]


def fingerprint(data):
    return hashlib.sha256(
        json.dumps(
            data, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()


def lookup(db, scope, key, digest):
    if key is None:
        return None
    row = db.execute(
        "SELECT digest,response FROM agent_receipts WHERE scope=? AND key=?",
        (scope, key),
    ).fetchone()
    if row and row["digest"] != digest:
        raise HTTPException(409, "幂等键已绑定不同的请求")
    return json.loads(row["response"]) if row else None


def remember(db, scope, key, digest, result):
    if key is not None:
        db.execute(
            "INSERT INTO agent_receipts VALUES(?,?,?,?)",
            (scope, key, digest, json.dumps(result)),
        )
    return result
