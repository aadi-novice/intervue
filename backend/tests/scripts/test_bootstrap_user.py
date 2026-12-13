from app.core import security
from app.models.tenancy import Membership
from app.scripts.bootstrap_user import bootstrap


def test_creates_verified_owner_and_is_idempotent(db_session):
    user, org = bootstrap(db_session, "Owner@Example.com", "Owner", "Demo Hiring", "Str0ng-Passw0rd!")
    assert user.email == "owner@example.com" and user.email_verified_at is not None
    assert security.verify_password("Str0ng-Passw0rd!", user.password_hash)
    m = db_session.query(Membership).filter_by(user_id=user.id, org_id=org.id).one()
    assert m.role in ("owner", "admin")

    again_user, again_org = bootstrap(db_session, "owner@example.com", "Owner", "Demo Hiring", "An0ther-Passw0rd!")
    assert (again_user.id, again_org.id) == (user.id, org.id)
    assert security.verify_password("An0ther-Passw0rd!", again_user.password_hash)
