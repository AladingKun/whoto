"""About Whoto: who made it, and what it is built with."""

AUTHOR, SITE, CODE = "Alading Kun", "https://aladingkun.com", "https://github.com/AladingKun/whoto"
BUILT_WITH = (  # what, name, link, licence
    ("Face models", "InsightFace", "https://github.com/deepinsight/insightface", "non-commercial use only"),
    ("Accurate face finder", "Immich", "https://immich.app", ""),
    ("Search model", "SigLIP 2", "https://huggingface.co/google/siglip2-base-patch16-224", "Apache 2.0"),
    ("Place names", "GeoNames", "https://www.geonames.org", "CC BY 4.0"),
    ("Maps", "OpenStreetMap", "https://www.openstreetmap.org/copyright", ""),
    ("Map viewer", "Leaflet", "https://leafletjs.com", ""))


def register(app, S):
    """Add these pages to the app. S: what the pages share (shared.build)."""
    out = lambda url, text, cls="": f'<a class="notr {cls}" href="{url}" target="_blank" rel="noopener noreferrer">{text}</a>'

    @app.route("/about")
    def about():
        rows = "".join(f'<div><span class="muted">{what}</span><span>{out(url, name)}' + (f' <span class="muted">· <span>{lic}</span></span>' if lic else "")
                       + '</span></div>' for what, name, url, lic in BUILT_WITH)
        initials = "".join(w[0] for w in AUTHOR.split())
        body = ('<div class="about"><div class="abhead"><span class="lg"></span><h1 class="notr">Whoto</h1>'
                '<p class="muted">Find the people in your memories. A private photo organiser that runs entirely on your computer.</p></div>'
                f'<section class="abcard abme"><span class="abin notr" aria-hidden="true">{initials}</span><div><span class="muted">Created by</span>'
                f'<h2 class="notr">{AUTHOR}</h2><div class="bar">{out(SITE, SITE.split("//")[1], "btn pri")}{out(CODE, "GitHub", "btn")}</div></div></section>'
                f'<section class="abcard"><h2>Built with</h2><div class="abrows">{rows}</div></section></div>')
        return S.page("About", body, "settings")
