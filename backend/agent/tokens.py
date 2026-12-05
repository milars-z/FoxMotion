"""Operator-only, local credential management. Store only token digests."""

import argparse
import hashlib
import os
import secrets
import sqlite3
from contextlib import closing

from backend.config import Settings

SCOPES = frozenset({"read", "library", "generate", "process", "feedback", "operator"})


def vault(cfg):
    root = cfg.data_dir.resolve().parent / (cfg.data_dir.resolve().name + "-agent-auth")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / "tokens.sqlite3"
    db = sqlite3.connect(path)
    if os.name != "nt":
        root.chmod(0o700)
        path.chmod(0o600)
    db.execute(
        "CREATE TABLE IF NOT EXISTS credentials(name TEXT PRIMARY KEY,digest TEXT UNIQUE NOT NULL,scopes TEXT NOT NULL)"
    )
    return db


def issue(cfg, name, scopes):
    if (
        not name.strip()
        or not scopes
        or not set(scopes) <= SCOPES
        or ("operator" in scopes and set(scopes) != {"operator"})
    ):
        raise ValueError("需要名称和有效的权限范围")
    token = "fxm_" + secrets.token_urlsafe(32)
    with closing(vault(cfg)) as db, db:
        db.execute(
            "INSERT INTO credentials VALUES(?,?,?)",
            (
                name,
                hashlib.sha256(token.encode()).hexdigest(),
                " ".join(sorted(set(scopes))),
            ),
        )
    return token


def grants(cfg, token):
    if not token.startswith("fxm_") or len(token) > 100:
        return set()
    with closing(vault(cfg)) as db:
        row = db.execute(
            "SELECT scopes FROM credentials WHERE digest=?",
            (hashlib.sha256(token.encode()).hexdigest(),),
        ).fetchone()
    return set(row[0].split()) if row else set()


def operator_access(cfg, authorization):
    import base64
    import binascii

    if not authorization.lower().startswith("basic "):
        return False
    try:
        user, token = (
            base64.b64decode(authorization[6:], validate=True).decode().split(":", 1)
        )
    except (ValueError, UnicodeError, binascii.Error):
        return False
    return user == "studio" and grants(cfg, token) == {"operator"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("issue")
    add.add_argument("name")
    add.add_argument("--scopes", nargs="+", required=True, choices=sorted(SCOPES))
    sub.add_parser("revoke").add_argument("name")
    sub.add_parser("list")
    a = p.parse_args()
    cfg = Settings()
    if a.cmd == "issue":
        print(issue(cfg, a.name, a.scopes))
        return
    with closing(vault(cfg)) as db, db:
        if a.cmd == "revoke":
            db.execute("DELETE FROM credentials WHERE name=?", (a.name,))
        else:
            for name, scopes in db.execute("SELECT name,scopes FROM credentials"):
                print(name, scopes)


if __name__ == "__main__":
    main()
