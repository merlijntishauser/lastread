"""What a browser may do with the pages, said with every answer.

A second lock. Titles, authors and names are escaped where they are put in
a page; should one slip through, the browser still runs no script from it.
No other site can show the pages in a frame, to have someone click there
on what they do not see.

No form-action: connecting to Hardcover, and a sign-in that ran out at the
proxy in front, answer a form with an address on another site, and browsers
hold that to form-action too."""

from __future__ import annotations

import base64
import hashlib

from starlette.datastructures import MutableHeaders

# The one script in the page itself: the stored theme, before the first paint (kobo.js handles the switch).
FIRST_PAINT = "try{var t=localStorage.getItem('kobo-theme');if(t==='light'||t==='dark')document.documentElement.dataset.theme=t}catch(e){}"

POLICY = "; ".join(
    (
        "default-src 'none'",
        f"script-src 'self' 'sha256-{base64.b64encode(hashlib.sha256(FIRST_PAINT.encode()).digest()).decode()}'",
        "style-src 'self' 'unsafe-inline'",  # the gauges' widths are style attributes
        "img-src 'self'",
        "font-src 'self'",
        "connect-src 'self'",
        "base-uri 'none'",
        "frame-ancestors 'none'",
    )
)


class Headers:
    """Put around everything else, so that refusals carry them as well."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        async def send_with(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Content-Security-Policy"] = POLICY
                headers["X-Content-Type-Options"] = "nosniff"
            await send(message)

        await self.app(scope, receive, send_with if scope["type"] == "http" else send)
