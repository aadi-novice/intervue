"""Report every user account and how active it is, newest sign-up first.

Read-only. Run inside the backend container:

    python -m app.scripts.list_users          # aligned table
    python -m app.scripts.list_users --json   # one JSON array, for jq

Last activity is the latest of: last password login, latest session (refresh token) issued
(token rotation and OAuth sign-ins create these), and latest audit-log event by the user.
"""

import argparse
import json
import sys
from collections import defaultdict
from datetime import UTC, datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.candidate import Candidate
from app.models.role import Role
from app.models.tenancy import AuditLog, Membership, OAuthAccount, Organization, RefreshToken, User


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="seconds") if dt else None


def collect(db: Session) -> list[dict]:
    providers: dict[int, set[str]] = defaultdict(set)
    for uid, provider in db.query(OAuthAccount.user_id, OAuthAccount.provider):
        providers[uid].add(provider)
    last_session = dict(
        db.query(RefreshToken.user_id, func.max(RefreshToken.created_at)).group_by(RefreshToken.user_id)
    )
    last_audit = dict(
        db.query(AuditLog.user_id, func.max(AuditLog.created_at))
        .filter(AuditLog.user_id.is_not(None))
        .group_by(AuditLog.user_id)
    )
    roles = dict(db.query(Role.org_id, func.count(Role.id)).group_by(Role.org_id))
    candidates = dict(db.query(Candidate.org_id, func.count(Candidate.id)).group_by(Candidate.org_id))
    orgs_by_user: dict[int, list[dict]] = defaultdict(list)
    for uid, org_id, org_name, role in (
        db.query(Membership.user_id, Organization.id, Organization.name, Membership.role)
        .join(Organization, Organization.id == Membership.org_id)
        .order_by(Organization.name)
    ):
        orgs_by_user[uid].append(
            {"name": org_name, "role": role, "roles": roles.get(org_id, 0), "candidates": candidates.get(org_id, 0)}
        )

    rows = []
    for u in db.query(User).order_by(User.created_at.desc(), User.id.desc()):
        methods = (["password"] if u.password_hash else []) + sorted(providers.get(u.id, ()))
        seen = [d for d in (_aware(u.last_login_at), _aware(last_session.get(u.id)), _aware(last_audit.get(u.id))) if d]
        rows.append(
            {
                "email": u.email,
                "full_name": u.full_name,
                "created_at": _iso(_aware(u.created_at)),
                "email_verified": u.email_verified_at is not None,
                "auth": methods or ["none"],
                "orgs": orgs_by_user.get(u.id, []),
                "last_activity": _iso(max(seen)) if seen else None,
            }
        )
    return rows


def _table(rows: list[dict]) -> str:
    head = ["email", "name", "created", "verified", "auth", "last activity", "orgs (role: roles/candidates)"]
    body = [
        [
            r["email"],
            r["full_name"],
            (r["created_at"] or "")[:16],
            "yes" if r["email_verified"] else "no",
            "+".join(r["auth"]),
            (r["last_activity"] or "never")[:16],
            "; ".join(f"{o['name']} ({o['role']}: {o['roles']}/{o['candidates']})" for o in r["orgs"]) or "-",
        ]
        for r in rows
    ]
    widths = [max(len(str(x)) for x in col) for col in zip(head, *body, strict=False)]
    lines = ["  ".join(str(c).ljust(w) for c, w in zip(row, widths, strict=False)).rstrip() for row in [head, *body]]
    lines.insert(1, "  ".join("-" * w for w in widths))
    lines.append(f"\n{len(rows)} user(s)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--json", action="store_true", help="print JSON instead of a table")
    a = p.parse_args(argv)
    with SessionLocal() as db:
        rows = collect(db)
    print(json.dumps(rows, indent=2) if a.json else _table(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
