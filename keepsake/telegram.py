"""A very small Telegram Bot API client."""
import json
import urllib.error
import urllib.request


class ApiError(Exception):
    def __init__(self, code, text, retry_after=0):
        super().__init__(f"{code} {text}")
        self.code, self.text, self.retry_after = code, text, retry_after


class Api:
    def __init__(self, token, base="https://api.telegram.org"):
        self._root = f"{base}/bot{token}/"

    def __call__(self, method, **params):
        request = urllib.request.Request(self._root + method, json.dumps(params).encode(),
                                         {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=params.get("timeout", 0) + 20) as response:
                return json.load(response)["result"]
        except urllib.error.HTTPError as e:
            try:
                detail = json.load(e)
            except ValueError:
                detail = {}
            # "from None" keeps the request URL, which contains the token, out of tracebacks.
            raise ApiError(e.code, detail.get("description", "error"),
                           detail.get("parameters", {}).get("retry_after", 0)) from None
