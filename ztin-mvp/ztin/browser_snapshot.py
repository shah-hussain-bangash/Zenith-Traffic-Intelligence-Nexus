"""Render a bounded, inert document outline from an authorized HTTPS HTML sample.
Never navigate Chromium to a remote site or load its raw markup, scripts or assets.
"""
import html
import os
import time
from html.parser import HTMLParser

MAX_BLOCKS = 80
MAX_TEXT = 24000
SKIP = {"script", "style", "template", "noscript", "iframe", "object", "svg", "canvas", "head"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCKS = HEADINGS | {"p", "li", "blockquote", "pre", "td", "th", "div", "section", "article", "main", "header", "footer", "nav", "br"}


def enabled():
    return os.getenv("ZTIN_QA_BROWSER_SNAPSHOT") == "1"


class Outline(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = []
        self.blocks = []
        self.total = 0
        self.tag = "p"
        self.parts = []
        self.headings = 0
        self.links = 0

    def flush(self):
        value = " ".join(" ".join(self.parts).split())[:min(1200, MAX_TEXT-self.total)]
        if value and len(self.blocks)<MAX_BLOCKS:
            self.blocks.append((self.tag,value))
            self.total += len(value)
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if self.skip:
            if tag in SKIP:self.skip.append(tag)
            return
        if tag in SKIP:
            self.flush()
            self.skip.append(tag)
            return
        if tag == "a":self.links += 1
        if tag in BLOCKS:
            self.flush()
            self.tag = tag if tag in HEADINGS else "p"
            if tag in HEADINGS:self.headings += 1

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip[-1]:self.skip.pop()
            return
        if tag in BLOCKS:
            self.flush()
            self.tag="p"

    def handle_data(self,data):
        if not self.skip and self.total<MAX_TEXT and len(self.blocks)<MAX_BLOCKS:
            remaining=1200-sum(map(len,self.parts))
            if remaining>0:self.parts.append(data[:remaining])


def inert_document(sample):
    outline=Outline()
    outline.feed(sample)
    outline.close()
    outline.flush()
    # All remote text is escaped. No remote attributes, URLs, tags, CSS or script survive.
    content="".join("<"+tag+">"+html.escape(value)+"</"+tag+">" for tag,value in outline.blocks)
    document=("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
              "<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'\">"
              "<meta name='viewport' content='width=device-width,initial-scale=1'>"
              "<style>body{font:16px/1.5 system-ui;margin:24px;overflow-wrap:anywhere}h1,h2,h3{line-height:1.2}</style>"
              "</head><body>"+content+"</body></html>")
    return document,outline.headings,outline.links,len(outline.blocks)


def render_outline(sample, viewport=None):
    """Return separate rendering evidence; the browser is offline and starts with a clean context."""
    started=time.monotonic()
    try:
        document,headings,links,blocks=inert_document(sample)
    except (ValueError,AssertionError):
        return {"state":"parse_error"}
    if not blocks:
        return {"state":"empty_outline","headings":headings,"links":links,"blocks":blocks}
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"state":"browser_unavailable","headings":headings,"links":links,"blocks":blocks}
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True,chromium_sandbox=True,timeout=12000)
            try:
                context=browser.new_context(offline=True,java_script_enabled=False,service_workers="block",viewport=viewport or {"width":1280,"height":800})
                context.route("**/*",lambda route:route.abort())
                page=context.new_page()
                page.set_content(document,wait_until="load",timeout=8000)
                # Evaluate our trusted diagnostic expression only; remote scripts never run.
                measures=page.evaluate("() => ({height: document.documentElement.scrollHeight, width: document.documentElement.scrollWidth, viewport: innerWidth})")
                context.close()
            finally:
                browser.close()
        return {"state":"rendered","elapsed_ms":round((time.monotonic()-started)*1000),
                "headings":headings,"links":links,"blocks":blocks,"height":measures["height"],
                "overflow":measures["width"]>measures["viewport"]}
    except Exception:
        # Do not return local paths, shell diagnostics or sensitive environment information.
        return {"state":"browser_error","headings":headings,"links":links,"blocks":blocks}
