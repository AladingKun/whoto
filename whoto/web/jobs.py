"""What Whoto is doing in the background, for the button shown on every page (static/js/progress.js)."""

from .. import nvidia


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    from flask import jsonify
    JOBS = (("scan", S.JOB, "/folders"), ("look", S.LOOK, "/search"), ("places", S.PLACES, "/photos?as=map"), ("copies", S.COPIES, "/copies"),
            ("export", S.EXP, "/"), ("meta", S.META, "/edits"), ("trash", S.TRASH, "/trash"), ("nvidia", nvidia.JOB, "/settings"))

    @app.route("/api/jobs")
    def api_jobs():
        """jobs: what runs now. ended: how the others ended the last time."""
        def text(k, j):
            return "Downloading NVIDIA’s files" if k == "nvidia" and j["state"] != "error" else j["text"] or "Working …"
        return jsonify(jobs=[dict(k=k, text=text(k, j), done=j["done"], total=j["total"], href=u) for k, j, u in JOBS if j["state"] == "running"],
                       ended={k: dict(state=j["state"], text="Done" if k in ("places", "copies", "nvidia", "look") and j["state"] == "done" else text(k, j), href=u)
                              for k, j, u in JOBS if j["state"] in ("done", "stopped", "error")})
