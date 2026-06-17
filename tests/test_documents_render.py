"""Tests for the hosted-document trust boundary (:mod:`neura.documents.render`).

This is the security core of the hosted-documents feature: every byte of
user-supplied content passes through ``sanitize_html`` / ``render_markdown``
before it reaches a browser, and every served response carries the strict CSP
from ``security_headers``. The tests below exercise the dangerous cases
directly -- script stripping, event-handler removal, ``javascript:``/``data:``
URL dropping -- alongside the happy paths (safe tags survive, CommonMark
renders) and the response-framing helpers.
"""

from __future__ import annotations

from neura.documents.render import (
    build_page,
    render_body,
    render_document,
    render_full_page,
    render_markdown,
    sandbox_headers,
    sanitize_html,
    security_headers,
)


class TestSandboxHeaders:
    def test_uses_sandbox_directive_without_same_origin(self) -> None:
        h = sandbox_headers()
        csp = h["Content-Security-Policy"]
        assert "sandbox allow-scripts" in csp
        assert "allow-same-origin" not in csp  # opaque origin isolation
        assert "frame-ancestors 'self'" in csp
        assert h["X-Content-Type-Options"] == "nosniff"
        assert "noindex" in h["X-Robots-Tag"]

    def test_frame_ancestors_honored(self) -> None:
        assert (
            "frame-ancestors 'none'"
            in sandbox_headers(frame_ancestors="'none'")["Content-Security-Policy"]
        )


class TestRenderDocument:
    def test_internal_html_served_verbatim(self) -> None:
        raw = b"<style>.a{color:red}</style><div onclick='x()'>hi</div><script>go()</script>"
        html, headers = render_document(
            visibility="project", doc_type="html", title="t", raw_bytes=raw
        )
        # Rich content kept intact (NOT sanitized) for internal docs...
        assert "<style>.a{color:red}</style>" in html
        assert "<script>go()</script>" in html
        assert "onclick='x()'" in html
        # ...made safe by the sandbox CSP instead.
        assert "sandbox allow-scripts" in headers["Content-Security-Policy"]

    def test_internal_markdown_rendered_and_wrapped(self) -> None:
        html, headers = render_document(
            visibility="project", doc_type="markdown", title="t", raw_bytes=b"# Hi"
        )
        assert "<h1>Hi</h1>" in html
        assert "<!doctype html>" in html
        assert "sandbox allow-scripts" in headers["Content-Security-Policy"]

    def test_public_html_sanitized_and_strict(self) -> None:
        raw = b"<div>safe</div><script>steal()</script>"
        html, headers = render_document(
            visibility="public", doc_type="html", title="t", raw_bytes=raw, frame_ancestors="'none'"
        )
        assert "<script" not in html.lower()  # sanitized
        csp = headers["Content-Security-Policy"]
        assert "default-src 'none'" in csp
        assert "frame-ancestors 'none'" in csp


class TestSanitizeHtml:
    """``sanitize_html`` is the single funnel for user HTML fragments."""

    def test_strips_script_tags(self) -> None:
        out = sanitize_html("<p>safe</p><script>alert(1)</script>")
        assert "<script" not in out
        assert "alert(1)" not in out
        assert "<p>safe</p>" in out

    def test_removes_event_handler_attributes(self) -> None:
        out = sanitize_html('<a href="https://x.com" onclick="steal()">t</a>')
        assert "onclick" not in out
        assert "steal()" not in out
        assert 'href="https://x.com"' in out

    def test_removes_onerror_on_img(self) -> None:
        out = sanitize_html('<img src="https://x.com/a.png" onerror="x()">')
        assert "onerror" not in out

    def test_drops_javascript_url_on_anchor(self) -> None:
        out = sanitize_html('<a href="javascript:alert(1)">click</a>')
        assert "javascript:" not in out
        assert "href" not in out
        assert ">click</a>" in out

    def test_drops_data_url_on_anchor(self) -> None:
        out = sanitize_html('<a href="data:text/html,<script>x</script>">click</a>')
        assert "data:" not in out
        assert "href" not in out

    def test_keeps_safe_tags(self) -> None:
        raw = (
            "<h1>Title</h1><p>Para with <strong>bold</strong> and "
            "<code>code</code>.</p>"
            '<a href="https://safe.example/page">link</a>'
            "<table><tr><td>cell</td></tr></table>"
        )
        out = sanitize_html(raw)
        for fragment in ("<h1>", "<p>", "<strong>", "<code>", "<table>", "<td>"):
            assert fragment in out
        assert 'href="https://safe.example/page"' in out

    def test_link_rel_adds_noopener_noreferrer_nofollow(self) -> None:
        out = sanitize_html('<a href="https://x.com">t</a>')
        assert 'rel="noopener noreferrer nofollow"' in out

    def test_drops_iframe(self) -> None:
        out = sanitize_html('<iframe src="https://evil.example"></iframe>')
        assert "<iframe" not in out

    def test_drops_form_and_object_and_embed(self) -> None:
        raw = "<form action=\"/x\"><input></form><object data='x'></object><embed src='x'>"
        out = sanitize_html(raw)
        assert "<form" not in out
        assert "<object" not in out
        assert "<embed" not in out

    def test_empty_input_is_empty_output(self) -> None:
        assert sanitize_html("") == ""


class TestRenderMarkdown:
    """``render_markdown`` renders CommonMark, then sanitizes as a backstop."""

    def test_heading_renders_to_h1(self) -> None:
        out = render_markdown("# Hello")
        assert "<h1>" in out
        assert "Hello" in out

    def test_bold_renders_to_strong(self) -> None:
        out = render_markdown("**bold**")
        assert "<strong>bold</strong>" in out

    def test_link_renders_with_rel(self) -> None:
        out = render_markdown("[link](https://safe.example)")
        assert 'href="https://safe.example"' in out
        assert 'rel="noopener noreferrer nofollow"' in out

    def test_raw_script_in_markdown_is_escaped_not_live(self) -> None:
        out = render_markdown("# Title\n\n<script>alert(1)</script>")
        assert "<script>alert(1)</script>" not in out
        assert "&lt;script&gt;" in out

    def test_javascript_url_in_markdown_link_not_live_anchor(self) -> None:
        # Even if markdown produced an anchor, sanitize_html drops a
        # javascript: href -- there must be no live href carrying the scheme.
        out = render_markdown("[x](javascript:alert(1))")
        assert 'href="javascript:' not in out
        assert "<a href" not in out or "javascript:" not in out


class TestRenderBody:
    """``render_body`` dispatches on doc_type and decodes bytes."""

    def test_markdown_dispatch(self) -> None:
        out = render_body("markdown", b"# Heading")
        assert "<h1>" in out

    def test_html_dispatch_sanitizes(self) -> None:
        out = render_body("html", b"<p>ok</p><script>bad()</script>")
        assert "<p>ok</p>" in out
        assert "<script" not in out

    def test_invalid_utf8_is_replaced_not_raised(self) -> None:
        out = render_body("html", b"<p>\xff\xfeok</p>")
        assert "<p>" in out


class TestBuildPageAndFullPage:
    """``build_page`` frames a sanitized body; the title is HTML-escaped."""

    def test_title_is_escaped(self) -> None:
        page = build_page(title="My <doc>", body_html="<p>x</p>")
        assert "<title>My &lt;doc&gt;</title>" in page
        assert "<title>My <doc></title>" not in page

    def test_body_is_wrapped(self) -> None:
        page = build_page(title="t", body_html="<p>hello world</p>")
        assert "<p>hello world</p>" in page
        assert "<main>" in page
        assert page.startswith("<!doctype html>")

    def test_empty_title_falls_back(self) -> None:
        page = build_page(title="", body_html="<p>x</p>")
        assert "<title>Document</title>" in page

    def test_render_full_page_end_to_end(self) -> None:
        page = render_full_page(title="My <doc>", doc_type="markdown", raw_bytes=b"# Hi\n\n**b**")
        assert "<title>My &lt;doc&gt;</title>" in page
        assert "<h1>" in page
        assert "<strong>b</strong>" in page

    def test_render_full_page_html_sanitizes(self) -> None:
        page = render_full_page(
            title="t", doc_type="html", raw_bytes=b"<p>ok</p><script>x()</script>"
        )
        assert "<script" not in page
        assert "<p>ok</p>" in page


class TestSecurityHeaders:
    """The CSP + hardening headers on every served document."""

    def test_default_src_none_in_csp(self) -> None:
        headers = security_headers()
        assert "default-src 'none'" in headers["Content-Security-Policy"]

    def test_nosniff_header(self) -> None:
        headers = security_headers()
        assert headers["X-Content-Type-Options"] == "nosniff"

    def test_referrer_and_corp_headers(self) -> None:
        headers = security_headers()
        assert headers["Referrer-Policy"] == "no-referrer"
        assert headers["Cross-Origin-Resource-Policy"] == "same-origin"

    def test_robots_tag_present_when_not_indexed(self) -> None:
        headers = security_headers(index=False)
        assert headers["X-Robots-Tag"] == "noindex, nofollow"

    def test_robots_tag_absent_when_indexed(self) -> None:
        headers = security_headers(index=True)
        assert "X-Robots-Tag" not in headers

    def test_frame_ancestors_default_none(self) -> None:
        headers = security_headers()
        assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]

    def test_frame_ancestors_honors_argument(self) -> None:
        headers = security_headers(frame_ancestors="'self'")
        assert "frame-ancestors 'self'" in headers["Content-Security-Policy"]
        assert "frame-ancestors 'none'" not in headers["Content-Security-Policy"]

    def test_csp_forbids_scripts(self) -> None:
        csp = security_headers()["Content-Security-Policy"]
        assert "script-src" not in csp
        assert "base-uri 'none'" in csp
        assert "form-action 'none'" in csp
