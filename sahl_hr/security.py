"""Response headers for the Sahl HR page and its API (after_request hook).

The page loads only its own script (no inline script), so the CSP blocks any
injected script even if some text escaped the interface's escaping. Headers
already set by a proxy (nginx) are kept."""

CSP = "; ".join((
	"default-src 'self'",
	"script-src 'self'",
	"style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
	"font-src 'self' data: https://fonts.gstatic.com",
	"img-src 'self' data: blob:",
	"connect-src 'self'",
	"object-src 'none'",
	"base-uri 'self'",
	"form-action 'self'",
	"frame-ancestors 'self'",
))

HEADERS = {
	"X-Content-Type-Options": "nosniff",
	"Referrer-Policy": "same-origin",
}


def add_headers(response=None, request=None):
	if response is None or request is None:
		return
	path = request.path or ""
	if path == "/sahl" or path.startswith("/sahl/"):
		response.headers.setdefault("Content-Security-Policy", CSP)
	elif not path.startswith("/api/method/sahl_hr."):
		return
	for k, v in HEADERS.items():
		response.headers.setdefault(k, v)
