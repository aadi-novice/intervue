"""A fake Greenhouse (Harvest v3 + OAuth token endpoint) served over httpx.MockTransport."""

import json
from urllib.parse import parse_qs

import httpx

PDF = b"%PDF-1.4\n%fake but magic-byte valid\n"
FILES_HOST = "https://files.example-greenhouse-s3.com"


class FakeGreenhouse:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.valid = ("cid", "csecret")
        self.jobs = [{"id": 101, "name": "Backend Engineer", "status": "open", "notes": "<p>notes</p>"},
                     {"id": 102, "name": "Designer", "status": "open"}]
        self.posts = [{"id": 1, "job_id": 101, "live": True, "content": "<p>Build <b>APIs</b></p><ul><li>Rust</li></ul>"}]
        self.stages = [{"id": 1, "job_id": 101, "name": "Application Review"},
                       {"id": 2, "job_id": 101, "name": "Recruiter Screen"},
                       {"id": 3, "job_id": 101, "name": "Technical Interview"},
                       {"id": 4, "job_id": 101, "name": "Offer"}]
        self.apps: list[dict] = []
        self.people: dict[int, dict] = {}
        self.attachments: list[dict] = []
        self.files: dict[str, bytes] = {}
        self.page_size = 100
        self.throttle = 0  # next N API calls answer 429
        self.retry_after = "2"
        self.notes: list[dict] = []
        self.note_status = 200
        self.tokens = 0
        self._saved: dict = {}
        self._q: dict = {}

    def add_application(self, app_id, cand_id, job_id=101, stage_id=1, status="in_process",
                        first="Gina", last="Green", email=None, resume=PDF, filename="cv.pdf"):
        self.apps.append({"id": app_id, "candidate_id": cand_id, "job_id": job_id,
                          "job_interview_stage_id": stage_id, "status": status})
        self.people[cand_id] = {
            "id": cand_id, "first_name": first, "last_name": last,
            "email_addresses": [{"value": email or f"{first.lower()}{cand_id}@example.com", "type": "personal"}],
            "phone_numbers": [{"value": "+1 555 0100", "type": "mobile"}],
        }
        if resume is not None:
            url = f"{FILES_HOST}/{app_id}/{filename}"
            self.files[url] = resume
            self.attachments.append({"id": app_id * 10, "application_id": app_id, "candidate_id": cand_id,
                                     "type": "resume", "filename": filename, "url": url,
                                     "created_at": "2026-10-01T00:00:00Z"})

    # -- plumbing -----------------------------------------------------------
    def _page(self, request, rows):
        q = self._q
        start = int(q["cursor"][0]) if "cursor" in q else 0
        chunk = rows[start:start + self.page_size]
        headers = {}
        if start + self.page_size < len(rows):
            nxt = f"{request.url.copy_with(query=None)}?cursor={start + self.page_size}"
            headers["Link"] = f'<{nxt}>; rel="next"'
        return httpx.Response(200, json=chunk, headers=headers)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = request.url
        if url.host != "auth.greenhouse.io" and url.host != "harvest.greenhouse.io":
            body = self.files.get(str(url))
            if body is None:
                return httpx.Response(404)
            return httpx.Response(200, content=body)
        if url.host == "auth.greenhouse.io":
            self.tokens += 1
            import base64
            cred = base64.b64decode(request.headers["authorization"][6:]).decode().split(":", 1)
            if tuple(cred) != self.valid:
                return httpx.Response(401, json={"error": "invalid_client"})
            return httpx.Response(200, json={"token_type": "Bearer", "access_token": "tok-123", "expires_in": 3600})
        if request.headers.get("authorization") != "Bearer tok-123":
            return httpx.Response(401)
        if self.throttle > 0:
            self.throttle -= 1
            return httpx.Response(429, headers={"Retry-After": self.retry_after})
        q = parse_qs(url.query.decode())
        path = url.path
        if "cursor" in q:  # a real cursor remembers the original filters
            q = {**self._saved[path], "cursor": q["cursor"]}
        else:
            self._saved[path] = q
        self._q = q
        if request.method == "POST" and path == "/v3/notes":
            self.notes.append(json.loads(request.content))
            return httpx.Response(self.note_status, json={"id": 1})
        csv = lambda k: [x for x in q.get(k, [""])[0].split(",") if x]  # noqa: E731
        if path == "/v3/jobs":
            ids = csv("ids")
            rows = [j for j in self.jobs if not ids or str(j["id"]) in ids]
            if "status" in q:
                rows = [j for j in rows if j["status"] == q["status"][0]]
            return self._page(request, rows)
        if path == "/v3/job_posts":
            return self._page(request, [p for p in self.posts if str(p["job_id"]) in csv("job_ids")])
        if path == "/v3/job_interview_stages":
            return self._page(request, [s for s in self.stages if str(s["job_id"]) in csv("job_ids")])
        if path == "/v3/applications":
            return self._page(request, [a for a in self.apps if str(a["job_id"]) in csv("job_ids")])
        if path == "/v3/candidates":
            return self._page(request, [p for i, p in self.people.items() if str(i) in csv("ids")])
        if path == "/v3/attachments":
            return self._page(request, [a for a in self.attachments if str(a["application_id"]) in csv("application_ids")])
        return httpx.Response(404)
