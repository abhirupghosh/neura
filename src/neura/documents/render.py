"""The trust boundary for hosted-document content: render + sanitize + frame.

Everything user-supplied passes through here before it reaches a browser:

* **markdown** → rendered to HTML by ``markdown-it-py`` (CommonMark; HTML
  embedded *inside* the markdown is NOT passed through raw — ``html=False``),
  then sanitized.
* **HTML** → sanitized directly.

Sanitization uses ``nh3`` (Rust ``ammonia`` bindings): it strips ``<script>``,
event-handler attributes (``onclick`` …), ``javascript:`` URLs, ``<iframe>``,
``<object>``, ``<embed>``, ``<form>``, and anything else not on the allow-list.
This is layer one. Layer two is the Content-Security-Policy on the response
(``default-src 'none'`` — no scripts can run even if one slipped through). The
public share service adds a third layer: a separate origin, so even a working
script could not touch the main app's cookies. Defense in depth on purpose —
hosting arbitrary user HTML is the highest-risk surface in this feature.

The rendered body is wrapped in a minimal self-contained page (inline CSS, no
external assets) so the CSP can forbid remote loads except images.
"""

from __future__ import annotations

import html as _html
from typing import Literal

import nh3
from markdown_it import MarkdownIt

DocType = Literal["markdown", "html"]

# nh3/ammonia ships a sane default tag allow-list (headings, lists, tables,
# code, blockquote, a, img, em/strong, etc.). We extend attributes minimally:
# class hooks for syntax highlighting and the standard table/anchor attrs.
# Everything else (script, style, iframe, object, embed, form, on* handlers,
# javascript: URLs) is dropped by default.
_ALLOWED_ATTRIBUTES = {
    **nh3.ALLOWED_ATTRIBUTES,
    "*": {"class", "id", "title"},
    # NOTE: no "rel" here — ``link_rel`` (set in ``sanitize_html``) manages it,
    # and nh3 rejects allowing both at once.
    "a": {"href", "title"},
    "img": {"src", "alt", "title", "width", "height"},
    "code": {"class"},
    "span": {"class"},
    "td": {"align"},
    "th": {"align"},
}

# Only http(s) + mailto links survive; this drops javascript:/data: URL
# vectors on anchors. (Images are additionally constrained by the CSP.)
_ALLOWED_URL_SCHEMES = {"http", "https", "mailto"}

_md = MarkdownIt("commonmark", {"html": False, "linkify": True, "typographer": True})


def sanitize_html(raw: str) -> str:
    """Strip everything dangerous from an HTML fragment.

    The single function every code path funnels user HTML through. Uses nh3's
    default tag allow-list plus the attribute/scheme tightenings above. Links
    are forced to ``rel="noopener noreferrer nofollow"`` and not opened in a
    new context implicitly.
    """
    return nh3.clean(
        raw,
        attributes=_ALLOWED_ATTRIBUTES,
        url_schemes=_ALLOWED_URL_SCHEMES,
        link_rel="noopener noreferrer nofollow",
    )


def render_markdown(raw: str) -> str:
    """Render CommonMark markdown to sanitized HTML.

    ``html=False`` means raw HTML *inside* the markdown is escaped by the
    renderer rather than passed through; we still sanitize the rendered output
    as a backstop so the two formats share one trust boundary.
    """
    return sanitize_html(_md.render(raw))


def render_body(doc_type: DocType, raw_bytes: bytes) -> str:
    """Decode + render document bytes to a sanitized HTML body fragment."""
    text = raw_bytes.decode("utf-8", errors="replace")
    if doc_type == "markdown":
        return render_markdown(text)
    return sanitize_html(text)


# Strict CSP: no scripts of any kind, inline styles only (our page shell uses a
# single <style>), images over https/data, nothing else. ``frame-ancestors``
# is parameterized: the public share service forbids embedding entirely; the
# in-app viewer allows the dashboard origin to frame it.
def security_headers(*, frame_ancestors: str = "'none'", index: bool = False) -> dict[str, str]:
    """Return the response headers that lock down a served document."""
    csp = (
        "default-src 'none'; "
        "img-src https: data:; "
        "style-src 'unsafe-inline'; "
        "font-src https: data:; "
        "base-uri 'none'; "
        "form-action 'none'; "
        f"frame-ancestors {frame_ancestors}"
    )
    headers = {
        "Content-Security-Policy": csp,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Cross-Origin-Resource-Policy": "same-origin",
    }
    if not index:
        headers["X-Robots-Tag"] = "noindex, nofollow"
    return headers


def sandbox_headers(*, frame_ancestors: str = "'self'") -> dict[str, str]:
    """Headers for INTERNAL (project, auth-gated) docs served rich-but-isolated.

    Internal documents are authored by — and visible only to — authenticated
    members of the owning project, so we serve their HTML verbatim (scripts,
    ``<style>``, charts, external CDN assets) instead of stripping it. Safety
    comes from the CSP ``sandbox`` directive **without** ``allow-same-origin``:
    the browser loads the document in a fresh *opaque* origin, so its scripts
    cannot read the app's cookies, localStorage, or same-origin DOM — and this
    holds even if the page is opened directly, not just inside an iframe. We
    deliberately do NOT add a ``default-src`` restriction so styles/scripts/
    images (inline and remote) all load and the doc renders as authored.

    This is the relaxed counterpart to :func:`security_headers`, which stays in
    force for ``public`` documents on the anonymous share domain.
    """
    csp = (
        "sandbox allow-scripts allow-popups allow-forms allow-modals allow-downloads; "
        f"frame-ancestors {frame_ancestors}"
    )
    return {
        "Content-Security-Policy": csp,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "X-Robots-Tag": "noindex, nofollow",
    }


_PAGE_CSS = """
:root { color-scheme: light dark; }
* { box-sizing: border-box; }
body {
  margin: 0; padding: 2.5rem 1rem;
  font: 16px/1.65 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto,
        Helvetica, Arial, sans-serif;
  color: #1f2328; background: #ffffff;
}
main { max-width: 46rem; margin: 0 auto; }
h1, h2, h3, h4 { line-height: 1.25; margin-top: 1.8em; }
h1 { font-size: 2rem; border-bottom: 1px solid #d0d7de; padding-bottom: .3em; }
h2 { font-size: 1.5rem; border-bottom: 1px solid #d0d7de; padding-bottom: .3em; }
a { color: #0969da; }
pre, code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
pre { background: #f6f8fa; padding: 1rem; overflow: auto; border-radius: 6px; }
code { background: #afb8c133; padding: .2em .4em; border-radius: 6px; font-size: 85%; }
pre code { background: none; padding: 0; }
blockquote { margin: 0; padding: 0 1em; color: #59636e; border-left: .25em solid #d0d7de; }
table { border-collapse: collapse; width: 100%; }
th, td { border: 1px solid #d0d7de; padding: .4em .8em; }
img { max-width: 100%; }
hr { border: 0; border-top: 1px solid #d0d7de; margin: 1.5rem 0; }
@media (prefers-color-scheme: dark) {
  body { color: #e6edf3; background: #0d1117; }
  h1, h2 { border-bottom-color: #30363d; }
  a { color: #4493f8; }
  pre { background: #161b22; }
  blockquote { color: #9198a1; border-left-color: #30363d; }
  th, td, hr { border-color: #30363d; }
}
""".strip()


def build_page(*, title: str, body_html: str) -> str:
    """Wrap a sanitized body fragment in a minimal self-contained HTML page.

    ``title`` is HTML-escaped (it comes from the user-supplied document name).
    The body is already sanitized by :func:`render_body` / :func:`sanitize_html`.
    No external assets are referenced, so the CSP can forbid remote loads.
    """
    safe_title = _html.escape(title or "Document")
    return (
        "<!doctype html>\n"
        '<html lang="en">\n<head>\n'
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{safe_title}</title>\n"
        f"<style>{_PAGE_CSS}</style>\n"
        "</head>\n<body>\n<main>\n"
        f"{body_html}\n"
        "</main>\n</body>\n</html>\n"
    )


def render_full_page(*, title: str, doc_type: DocType, raw_bytes: bytes) -> str:
    """End-to-end: decode → render/sanitize → frame into a full HTML page."""
    return build_page(title=title, body_html=render_body(doc_type, raw_bytes))


def render_document(
    *,
    visibility: str,
    doc_type: DocType,
    title: str,
    raw_bytes: bytes,
    frame_ancestors: str = "'self'",
) -> tuple[str, dict[str, str]]:
    """Render a document to ``(html, response_headers)`` per its visibility.

    * ``public`` (served anonymously on the share domain) → **strict**: the
      content is sanitized (:func:`render_body`) and locked behind
      :func:`security_headers` (``default-src 'none'``, no scripts).
    * anything else, i.e. ``project`` (auth-gated, internal) → **rich**:
      markdown is rendered to a framed page; uploaded HTML is served verbatim
      (full document, scripts + styles intact) behind :func:`sandbox_headers`,
      which isolates it to an opaque origin so it can render freely without
      reaching the app's session.

    ``frame_ancestors`` controls who may frame the response and is set by the
    caller, not the visibility: the main app passes ``'self'`` (its dashboard
    viewer embeds the doc); the public share service passes ``'none'``.
    """
    if visibility == "public":
        page = build_page(title=title, body_html=render_body(doc_type, raw_bytes))
        return page, security_headers(frame_ancestors=frame_ancestors)

    # Internal (project): serve rich content, isolated by the sandbox CSP.
    if doc_type == "markdown":
        html = build_page(
            title=title,
            body_html=render_markdown(raw_bytes.decode("utf-8", errors="replace")),
        )
    else:
        # Uploaded HTML is served verbatim — it is a full, self-contained
        # document authored by a trusted project member. The sandbox CSP, not
        # tag-stripping, is what makes this safe.
        html = raw_bytes.decode("utf-8", errors="replace")
    return html, sandbox_headers(frame_ancestors=frame_ancestors)
