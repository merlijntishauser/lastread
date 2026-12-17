"""For requests that carry a token: they go to the address they were meant
for, and nowhere else. urllib follows a redirect by itself, and takes the
Authorization header along to wherever it points: another host, or plain
http."""

from __future__ import annotations

import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an answer, not somewhere to go."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # the 3xx then comes back as an HTTPError, with its Location


def opener():
    """What to call instead of urllib.request.urlopen."""
    return urllib.request.build_opener(NoRedirect).open
