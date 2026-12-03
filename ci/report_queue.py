import json
from urllib.parse import urlencode, urlsplit

import net


def open_reports(base, token, **filters):
    origin = urlsplit(base)
    if origin.scheme != "https" or not origin.hostname or origin.username is not None or (
        origin.path not in ("", "/") or origin.query or origin.fragment
    ):
        raise ValueError("Expected an HTTPS origin for the report queue")

    endpoint = f"{base.rstrip('/')}/api/v1/reports-work/list"
    headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    params = {"state": "open", "sort": "number", "order": "asc", "limit": 200, **filters}
    previous = 0
    while True:
        response = net.fetch(f"{endpoint}?{urlencode(params)}", headers=headers, timeout=20, follow_redirects=False)
        reply = json.loads(response.body)
        if reply.get("success") is not True:
            raise ValueError("The report queue could not list open reports")
        page = reply["data"]
        items = page.get("items", [])
        if not isinstance(items, list):
            raise ValueError("The report queue returned an invalid list")
        for report in items:
            number = report["number"]
            if type(number) is not int or number <= previous:
                raise ValueError("The report queue returned out-of-order numbers")
            previous = number
            yield report
        cursor = page.get("next")
        if cursor is None:
            return
        if cursor != previous or cursor <= params.get("after", 0):
            raise ValueError("The report queue returned an invalid cursor")
        params["after"] = cursor
