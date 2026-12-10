#!/usr/bin/env python3
"""Convert a saved VitePress HTML page to readable Markdown."""
import sys, re
from html.parser import HTMLParser
from html import unescape


class MD(HTMLParser):
    SKIP = {"script", "style", "svg", "nav", "aside", "header", "footer"}

    def __init__(self):
        super().__init__()
        self.out = []
        self.skip_depth = 0
        self.in_pre = False
        self.in_code = False
        self.pre_buf = []
        self.in_a = False
        self.a_href = ""
        self.a_buf = []

    def handle_starttag(self, tag, attrs):
        if self.skip_depth:
            if tag in self.SKIP:
                self.skip_depth += 1
            return
        if tag in self.SKIP:
            self.skip_depth = 1
            return
        a = dict(attrs)
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.out.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "p":
            self.out.append("\n\n")
        elif tag == "li":
            self.out.append("\n- ")
        elif tag == "pre":
            self.in_pre = True
            self.pre_buf = []
        elif tag == "code" and not self.in_pre:
            self.in_code = True
        elif tag == "table":
            self.out.append("\n\n[TABLE]\n")
        elif tag == "tr":
            self.out.append("| ")
        elif tag in ("td", "th"):
            pass
        elif tag == "br":
            self.out.append("  \n")
        elif tag == "a":
            self.in_a = True
            self.a_href = a.get("href", "")
            self.a_buf = []
        elif tag == "div" and "vp-doc" in a.get("class", ""):
            pass

    def handle_endtag(self, tag):
        if self.skip_depth:
            if tag in self.SKIP:
                self.skip_depth -= 1
            return
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.out.append("\n\n")
        elif tag == "p":
            self.out.append("\n")
        elif tag == "pre":
            self.in_pre = False
            code = "".join(self.pre_buf).strip()
            self.out.append("\n```\n" + code + "\n```\n")
        elif tag == "code" and not self.in_pre:
            self.in_code = False
        elif tag == "tr":
            self.out.append(" |\n")
        elif tag == "td" or tag == "th":
            self.out.append(" | ")
        elif tag == "a" and self.in_a:
            txt = "".join(self.a_buf).strip()
            self.in_a = False
            if txt and self.a_href and not self.a_href.startswith("#"):
                self.out.append("[%s](%s)" % (txt, self.a_href))
            else:
                self.out.append(txt)

    def handle_data(self, data):
        if self.skip_depth:
            return
        if self.in_pre:
            self.pre_buf.append(data)
            return
        if self.in_a:
            self.a_buf.append(data)
            return
        if self.in_code:
            self.out.append("`" + data.strip() + "`")
            return
        self.out.append(data)


def extract_main(html):
    m = re.search(r"<main[^>]*>(.*)</main>", html, re.S)
    if m:
        return m.group(1)
    m = re.search(r'<div class="container[^"]*"[^>]*>(.*)', html, re.S)
    return m.group(1) if m else html


def main():
    src, dst = sys.argv[1], sys.argv[2]
    html = open(src, encoding="utf-8").read()
    title_m = re.search(r"<title>(.*?)</title>", html, re.S)
    title = unescape(title_m.group(1)).strip() if title_m else ""
    body = extract_main(html)
    p = MD()
    p.feed(body)
    md = "".join(p.out)
    md = re.sub(r"\n{3,}", "\n\n", md)
    md = re.sub(r"[ \t]+\n", "\n", md)
    md = md.replace("[TABLE]\n|", "[TABLE]\n|")
    with open(dst, "w", encoding="utf-8") as f:
        f.write("# %s\n\n来源: %s\n\n%s\n" % (title, src, md))


if __name__ == "__main__":
    main()
