"""Only this computer's own Whoto pages may talk to Whoto."""




def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import abort, request
    from urllib.parse import urlsplit

    # Only this computer's own Whoto pages may talk to Whoto. Whoto listens on 127.0.0.1, but every web page
    # open in the same browser can still send requests there:
    #  - Host: a site that points its own name at 127.0.0.1 ("DNS rebinding") could read your photos and
    #    names as if they were its own. Its name is in the Host header: only 127.0.0.1 / localhost pass.
    #  - Origin: another site's page could send changes (delete faces, export, take out a folder) without
    #    ever seeing the answer. Browsers say which page sent a POST: only Whoto's own pages pass.
    LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}

    def _where(netloc):  # "127.0.0.1:8765" -> ("127.0.0.1", 8765)
        try:
            u = urlsplit("//" + (netloc or ""))
            return (u.hostname or "").lower(), u.port or 80
        except ValueError:
            return "", 0

    @app.before_request
    def only_this_computer():
        host, port = _where(request.host)
        if host not in LOCAL_HOSTS:
            abort(403)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("Origin")
            if origin is not None:  # browsers send it with every POST (tools like curl leave it out)
                ohost, oport = _where(urlsplit(origin).netloc) if origin.startswith("http") else ("", 0)
                if ohost not in LOCAL_HOSTS or oport != port:
                    abort(403)
            elif request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                abort(403)
