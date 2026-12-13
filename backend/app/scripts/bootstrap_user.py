"""Create (or reset) a verified user and an organization they own, without the sign-up form.

Needed on a deployment with PUBLIC_SIGNUP=invite|closed, where the first account cannot register.
The password comes from an environment variable so it never lands in shell history:

    BOOTSTRAP_PASSWORD=... python -m app.scripts.bootstrap_user --email you@example.com --name "You" --org "Acme"
"""

import argparse
import os
import sys
from datetime import UTC, datetime

from app.core import security
from app.db.session import SessionLocal
from app.models.tenancy import Membership, Organization, User
from app.services import org_service
from app.services.auth_service import validate_password


def bootstrap(db, email: str, name: str, org_name: str, password: str) -> tuple[User, Organization]:
    email = email.strip().lower()
    validate_password(password)
    user = db.query(User).filter(User.email == email).first()
    if user is None:
        user = User(email=email, full_name=name)
        db.add(user)
    user.password_hash = security.hash_password(password)
    user.email_verified_at = user.email_verified_at or datetime.now(UTC)
    db.commit()
    db.refresh(user)
    org = (
        db.query(Organization)
        .join(Membership, Membership.org_id == Organization.id)
        .filter(Membership.user_id == user.id, Organization.name == org_name)
        .first()
    )
    if org is None:
        org = org_service.create_org(db, user, org_name)
    return user, org


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--email", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--org", required=True)
    p.add_argument("--password-env", default="BOOTSTRAP_PASSWORD")
    a = p.parse_args(argv)
    password = os.environ.get(a.password_env, "")
    if not password:
        print(f"Set {a.password_env} to the password.", file=sys.stderr)
        return 2
    with SessionLocal() as db:
        user, org = bootstrap(db, a.email, a.name, a.org, password)
        print(f"user {user.id} {user.email} owns org {org.id} {org.name!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
