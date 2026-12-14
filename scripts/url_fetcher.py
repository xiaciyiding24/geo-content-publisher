#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""零依赖网页正文提取：为 from-article 投放流程抓取文章标题/描述/正文。

用法:
    python url_fetcher.py <url> [--json] [--out FILE]

仅使用标准库（urllib + html.parser）。反爬站点抓取失败时如实报错，
由上层流程降级为让用户直接粘贴正文。
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
sys.dont_write_bytecode = True  # 交付包禁止生成 .pyc 字节码缓存（被其他脚本 import 时防残留）
import urllib.request
import zlib
from html.parser import HTMLParser
from typing import Optional
from urllib.parse import urlsplit

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)

ALLOWED_SCHEMES = {"http", "https"}

_SKIP_TAGS = {"script", "style", "noscript", "iframe", "svg", "template", "form"}


class _TextExtractor(HTMLParser):
    """提取 title / meta description / og 标签 / 正文段落。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.meta_description = ""
        self.og_title = ""
        self.og_description = ""
        self._in_title = False
        self._skip_depth = 0
        self._cur_heading: Optional[str] = None
        self._heading_buf: list[str] = []
        self.paragraphs: list[str] = []
        self.headings: list[tuple[str, str]] = []  # (level, text)
        self._para_buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "meta":
            name = (attrs.get("name") or attrs.get("property") or "").lower()
            content = (attrs.get("content") or "").strip()
            if name == "description" and content:
                self.meta_description = content
            elif name == "og:title" and content:
                self.og_title = content
            elif name in ("og:description", "twitter:description") and content:
                self.og_description = self.og_description or content
        elif tag in ("h1", "h2", "h3"):
            self._cur_heading = tag
            self._heading_buf = []
        elif tag == "p" and self._skip_depth == 0:
            self._para_buf = []

    def handle_endtag(self, tag):
        if tag in _SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif tag == "title":
            self._in_title = False
        elif tag == self._cur_heading:
            text = " ".join("".join(self._heading_buf).split())
            if text:
                self.headings.append((self._cur_heading, text))
            self._cur_heading = None
        elif tag == "p":
            text = " ".join("".join(self._para_buf).split())
            if len(text) >= 20:  # 过滤导航/版权等碎句
                self.paragraphs.append(text)
            self._para_buf = []

    def handle_data(self, data):
        if self._skip_depth:
            return
        if self._in_title:
            self.title += data
        if self._cur_heading:
            self._heading_buf.append(data)
        if self._para_buf is not None and data.strip():
            self._para_buf.append(data)


def _decompress(raw: bytes, encoding: str) -> bytes:
    """按 Content-Encoding 解压响应体（v1.3.0：gzip/deflate，抓取成功率显著提升）。"""
    enc = (encoding or "").strip().lower()
    if enc == "gzip":
        return gzip.decompress(raw)
    if enc == "deflate":
        # deflate 流可能是 zlib 包装或裸 deflate，两种都尝试
        try:
            return zlib.decompress(raw)
        except zlib.error:
            return zlib.decompress(raw, -zlib.MAX_WBITS)
    if enc == "br":
        # 标准库不支持 brotli；部分服务器会忽略 Accept-Encoding，这里仅防御性兜底
        try:
            import brotli  # type: ignore
            return brotli.decompress(raw)
        except ImportError:
            return raw
    return raw


_META_CHARSET_RE = re.compile(
    rb"""<meta[^>]+charset\s*=\s*["']?\s*([a-zA-Z0-9_\-]+)""", re.I)


def _sniff_charset(raw: bytes, header_charset: Optional[str]) -> Optional[str]:
    """编码探测优先级：HTTP 头 > HTML meta 声明（前 4KB）> None。"""
    if header_charset:
        try:
            "".encode(header_charset)
            return header_charset
        except LookupError:
            pass
    m = _META_CHARSET_RE.search(raw[:4096])
    if m:
        try:
            candidate = m.group(1).decode("ascii")
            "".encode(candidate)
            return candidate
        except (LookupError, UnicodeDecodeError):
            return None
    return None


def fetch_html(url: str, timeout: int = 20) -> str:
    scheme = urlsplit(url).scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        # from-article 的链接来自用户/Agent 输入，而 urlopen 支持 file://，
        # 不做协议白名单的话 file:///C:/Users/.../config.json 会被读进正文并写进报告。
        raise ValueError(f"仅支持 {'/'.join(sorted(ALLOWED_SCHEMES))} 链接，收到 {scheme or '(无协议)'}: {url[:80]}")
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT,
                      "Accept-Encoding": "gzip, deflate"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        content_encoding = resp.headers.get("Content-Encoding", "")
        header_charset = resp.headers.get_content_charset()
    raw = _decompress(raw, content_encoding)
    for enc in filter(None, [_sniff_charset(raw, header_charset), "utf-8", "gb18030"]):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def extract_article(html: str) -> dict:
    parser = _TextExtractor()
    parser.feed(html)
    title = (parser.og_title or parser.title).strip()
    description = (parser.meta_description or parser.og_description).strip()
    body = "\n\n".join(parser.paragraphs)
    return {
        "title": title,
        "description": description,
        "body": body,
        "headings": [{"level": lv, "text": tx} for lv, tx in parser.headings],
        "paragraph_count": len(parser.paragraphs),
    }


def fetch_article(url: str, timeout: int = 20) -> dict:
    html = fetch_html(url, timeout=timeout)
    result = extract_article(html)
    result["url"] = url
    return result


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="零依赖网页正文提取")
    ap.add_argument("url", help="文章链接")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出")
    ap.add_argument("--out", help="将结果写入文件（JSON）")
    ap.add_argument("--timeout", type=int, default=20)
    args = ap.parse_args(argv)

    try:
        result = fetch_article(args.url, timeout=args.timeout)
    except Exception as exc:  # noqa: BLE001 - CLI 需给出可读错误
        print(f"[FAIL] 抓取失败: {exc}", file=sys.stderr)
        print("提示: 该站点可能反爬，请改用 --content 直接粘贴正文。", file=sys.stderr)
        return 2

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(f"[OK] 已写入 {args.out}")
    elif args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"标题: {result['title']}")
        print(f"描述: {result['description']}")
        print(f"段落数: {result['paragraph_count']}")
        print("-" * 40)
        print(result["body"][:2000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
