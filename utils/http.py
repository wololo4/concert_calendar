import os

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry


def robust_session():
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=1,
        status_forcelist=[429, 500, 502, 503, 504, 530],
        raise_on_status=False,
    )
    adapter = HTTPAdapter(pool_connections=10, pool_maxsize=10, max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


class GitHubClient:
    def __init__(self, repo=None, token=None, session=None):
        self.repo = repo or os.environ.get("GITHUB_REPOSITORY")
        self.token = token or os.environ.get("GITHUB_TOKEN")
        self.session = session or robust_session()
        self.base = f"https://api.github.com/repos/{self.repo}" if self.repo else None
        self.headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
        } if self.token else {}

    @property
    def configured(self):
        return bool(self.base and self.token)

    def request(self, method, path, **kwargs):
        if not self.configured:
            return None
        response = self.session.request(
            method,
            f"{self.base}{path}",
            headers={**self.headers, **kwargs.pop("headers", {})},
            timeout=kwargs.pop("timeout", 15),
            **kwargs,
        )
        response.raise_for_status()
        return response

    def get_json(self, path, **kwargs):
        response = self.request("GET", path, **kwargs)
        return response.json() if response is not None else None

    def patch_json(self, path, payload):
        return self.request("PATCH", path, json=payload)

    def post_json(self, path, payload):
        return self.request("POST", path, json=payload)
