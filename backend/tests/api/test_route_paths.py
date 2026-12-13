"""Collection routes must answer without a trailing slash.

The Next.js `/api` proxy strips trailing slashes before forwarding, so a route that only exists as
`/roles/` makes FastAPI answer `/roles` with a 307 to an internal URL the browser cannot reach
("Failed to fetch" when creating a role). Both spellings must be served directly.
"""

import pytest
from fastapi.routing import APIRoute

from app.main import app


def test_no_public_route_requires_a_trailing_slash():
    paths = {r.path for r in app.routes if isinstance(r, APIRoute)}
    slash_only = sorted(p for p in paths if p != "/" and p.endswith("/") and p.rstrip("/") not in paths)
    assert slash_only == [], f"routes reachable only with a trailing slash: {slash_only}"


@pytest.mark.parametrize("path", ["/roles", "/candidates"])
def test_collection_list_without_slash_is_not_redirected(client, path):
    resp = client.get(path, follow_redirects=False)
    assert resp.status_code == 200


def test_create_role_without_slash_is_not_redirected(client):
    resp = client.post(
        "/roles",
        json={"name": "Backend Engineer", "experience_level": "Senior", "experience_required_years": 3},
        follow_redirects=False,
    )
    assert resp.status_code == 200, resp.text
