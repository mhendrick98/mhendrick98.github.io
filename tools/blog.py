#!/usr/bin/env python3
"""Local editor and static-site generator for the personal blog."""

from __future__ import annotations

import argparse
import datetime as dt
import errno
import html
import json
import re
import sys
import threading
import urllib.error
import urllib.request
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent
POSTS_DIRNAME = "posts"
EDITOR_DIR = Path(__file__).resolve().parent / "editor"
POST_FILE_RE = re.compile(r"^blog(\d+)\.html$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SAFE_URL_RE = re.compile(r"^(https?://|mailto:|/|\./|#)", re.IGNORECASE)
MAX_BODY_BYTES = 1_000_000
EMAIL = "rsfmike@hotmail.com"
SITE_AUTHOR = "Michael Hendrick"
DEFAULT_PORT = 8765
PORT_SEARCH_LIMIT = 20


class BlogError(Exception):
    """Raised when a post cannot be saved or generated."""


def posts_dir(root: Path) -> Path:
    return root / POSTS_DIRNAME


def post_json_path(root: Path, post_id: int) -> Path:
    return posts_dir(root) / f"blog{post_id}.json"


def post_html_name(post_id: int) -> str:
    return f"blog{post_id}.html"


def escape_html(value: str) -> str:
    return html.escape(value, quote=False)


def escape_attr(value: str) -> str:
    return html.escape(value, quote=True)


def format_posted_on(iso_date: str) -> str:
    date = dt.date.fromisoformat(iso_date)
    return f"{date.strftime('%B')} {date.day}, {date.year}"


def is_safe_url(url: str) -> bool:
    candidate = url.strip()
    if not candidate or any(ch in candidate for ch in ("\n", "\r", "\t", " ")):
        return False
    parsed = urlparse(candidate)
    if parsed.scheme and parsed.scheme.lower() not in {"http", "https", "mailto"}:
        return False
    return bool(SAFE_URL_RE.match(candidate))


def strip_markdown(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"\*(.+?)\*", r"\1", text)
    text = re.sub(r"^#{2,3}\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"^>\s?", "", text, flags=re.MULTILINE)
    text = re.sub(r"^[-*]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\d+\.\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def first_paragraph(body: str) -> str:
    for block in re.split(r"\n\s*\n", body.strip()):
        cleaned = strip_markdown(block)
        if cleaned:
            return cleaned
    return ""


def default_excerpt(body: str, limit: int = 180) -> str:
    excerpt = first_paragraph(body)
    if len(excerpt) <= limit:
        return excerpt
    truncated = excerpt[: limit - 1].rsplit(" ", 1)[0].rstrip(".,;:")
    return f"{truncated}…"


def render_inline(text: str) -> str:
    placeholders: list[str] = []

    def stash(fragment: str) -> str:
        placeholders.append(fragment)
        return f"\x00{len(placeholders) - 1}\x00"

    def replace_code(match: re.Match[str]) -> str:
        return stash(f"<code>{escape_html(match.group(1))}</code>")

    def replace_link(match: re.Match[str]) -> str:
        label = match.group(1)
        url = match.group(2).strip()
        if not is_safe_url(url):
            return escape_html(match.group(0))
        return stash(f'<a href="{escape_attr(url)}">{render_inline(label)}</a>')

    working = re.sub(r"`([^`]+)`", replace_code, text)
    working = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", replace_link, working)
    working = escape_html(working)
    working = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", working)
    working = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"<em>\1</em>", working)
    working = re.sub(
        r"\x00(\d+)\x00",
        lambda match: placeholders[int(match.group(1))],
        working,
    )
    return working


def render_markdown(body: str) -> str:
    lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue

        if line.startswith("```"):
            fence: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                fence.append(lines[i])
                i += 1
            if i < len(lines) and lines[i].startswith("```"):
                i += 1
            code = escape_html("\n".join(fence))
            blocks.append(f"<pre><code>{code}</code></pre>")
            continue

        heading = re.match(r"^(#{2,3})\s+(.+)$", line)
        if heading:
            level = len(heading.group(1))
            blocks.append(f"<h{level}>{render_inline(heading.group(2).strip())}</h{level}>")
            i += 1
            continue

        if re.match(r"^>\s?", line):
            quote: list[str] = []
            while i < len(lines) and re.match(r"^>\s?", lines[i]):
                quote.append(re.sub(r"^>\s?", "", lines[i]))
                i += 1
            inner = render_markdown("\n".join(quote))
            blocks.append(f"<blockquote>\n{inner}\n</blockquote>")
            continue

        if re.match(r"^[-*]\s+", line):
            items: list[str] = []
            while i < len(lines) and re.match(r"^[-*]\s+", lines[i]):
                item_text = re.sub(r"^[-*]\s+", "", lines[i])
                items.append(f"<li>{render_inline(item_text)}</li>")
                i += 1
            blocks.append("<ul>\n" + "\n".join(items) + "\n</ul>")
            continue

        if re.match(r"^\d+\.\s+", line):
            items = []
            while i < len(lines) and re.match(r"^\d+\.\s+", lines[i]):
                item_text = re.sub(r"^\d+\.\s+", "", lines[i])
                items.append(f"<li>{render_inline(item_text)}</li>")
                i += 1
            blocks.append("<ol>\n" + "\n".join(items) + "\n</ol>")
            continue

        paragraph = [line]
        i += 1
        while i < len(lines) and lines[i].strip() and not _is_block_start(lines[i]):
            paragraph.append(lines[i])
            i += 1
        text = " ".join(part.strip() for part in paragraph)
        blocks.append(f"<p>{render_inline(text)}</p>")

    return "\n\n".join(blocks)


def _is_block_start(line: str) -> bool:
    return bool(
        line.startswith("```")
        or re.match(r"^(#{2,3})\s+", line)
        or re.match(r"^>\s?", line)
        or re.match(r"^[-*]\s+", line)
        or re.match(r"^\d+\.\s+", line)
    )


def indent_html(fragment: str, spaces: int = 4) -> str:
    pad = " " * spaces
    return "\n".join(pad + line if line else "" for line in fragment.split("\n"))


def normalize_post(raw: dict[str, Any], *, require_id: bool = True) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise BlogError("Post must be a JSON object.")

    post_id = raw.get("id")
    if require_id:
        if not isinstance(post_id, int) or post_id < 1:
            raise BlogError("Post id must be a positive integer.")
    elif post_id is not None and (not isinstance(post_id, int) or post_id < 1):
        raise BlogError("Post id must be a positive integer.")

    title = str(raw.get("title") or "").strip()
    if not title:
        raise BlogError("Title is required.")
    if len(title) > 200:
        raise BlogError("Title must be 200 characters or fewer.")

    date = str(raw.get("date") or "").strip()
    if not ISO_DATE_RE.match(date):
        raise BlogError("Date must use YYYY-MM-DD.")
    try:
        dt.date.fromisoformat(date)
    except ValueError as exc:
        raise BlogError("Date must be a real calendar date.") from exc

    body = str(raw.get("body") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not body:
        raise BlogError("Body is required.")

    excerpt = str(raw.get("excerpt") or "").strip() or default_excerpt(body)
    if len(excerpt) > 400:
        raise BlogError("Excerpt must be 400 characters or fewer.")

    page_title = str(raw.get("pageTitle") or "").strip() or title
    if len(page_title) > 200:
        raise BlogError("Browser tab title must be 200 characters or fewer.")

    medium_url = str(raw.get("mediumUrl") or "").strip()
    if medium_url and not is_safe_url(medium_url):
        raise BlogError("Medium URL must be an http(s) link.")

    post = {
        "id": post_id,
        "title": title,
        "pageTitle": page_title,
        "date": date,
        "excerpt": excerpt,
        "mediumUrl": medium_url,
        "body": body,
    }
    return post


def load_posts(root: Path) -> list[dict[str, Any]]:
    directory = posts_dir(root)
    if not directory.exists():
        return []
    posts: list[dict[str, Any]] = []
    for path in sorted(directory.glob("blog*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise BlogError(f"{path.name} is not valid JSON.") from exc
        post = normalize_post(raw)
        expected = f"blog{post['id']}.json"
        if path.name != expected:
            raise BlogError(f"{path.name} does not match post id {post['id']}.")
        posts.append(post)
    posts.sort(key=lambda post: (post["date"], post["id"]), reverse=True)
    return posts


def next_post_id(root: Path) -> int:
    ids = [post["id"] for post in load_posts(root)]
    return (max(ids) + 1) if ids else 1


def write_post(root: Path, post: dict[str, Any]) -> dict[str, Any]:
    posts_dir(root).mkdir(parents=True, exist_ok=True)
    path = post_json_path(root, post["id"])
    path.write_text(json.dumps(post, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return post


def render_listing(posts: list[dict[str, Any]]) -> str:
    items = []
    for post in posts:
        href = post_html_name(post["id"])
        items.append(
            "\n".join(
                [
                    '    <div class="blog-item">',
                    "      <h3>",
                    f'        <a href="{escape_attr(href)}">{escape_html(post["title"])}</a>',
                    "      </h3>",
                    f"      <p>{escape_html(post['excerpt'])}</p>",
                    f'      <p class="meta">Posted on {escape_html(format_posted_on(post["date"]))}</p>',
                    "    </div>",
                ]
            )
        )
    listing = "\n\n".join(items)
    empty = "" if posts else "    <p>No posts yet.</p>\n\n"
    return f"""<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>Blog — {SITE_AUTHOR}</title>
    <link rel="stylesheet" href="style.css" />
  </head>
  <body>
    <h1>Blog</h1>

{empty}{listing}

    <p class="back"><a href="index.html">← Home</a></p>
  </body>
</html>
"""


def render_footer(post: dict[str, Any]) -> str:
    email_link = f'<a href="mailto:{EMAIL}">{EMAIL}</a>'
    if post["mediumUrl"]:
        medium_link = f'<a href="{escape_attr(post["mediumUrl"])}">Medium</a>'
        conversation = f"Email {email_link} or leave a comment on {medium_link}."
    else:
        conversation = f"Email {email_link}."
    return (
        "    <p>\n"
        "      Have some feedback? Want to start a conversation?\n"
        f"      {conversation}\n"
        "    </p>"
    )


def render_post_page(post: dict[str, Any]) -> str:
    body_html = indent_html(render_markdown(post["body"]))
    posted = escape_html(format_posted_on(post["date"]))
    return f"""<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>{escape_attr(post["pageTitle"])} — {SITE_AUTHOR}</title>
    <link rel="stylesheet" href="style.css" />
  </head>
  <body>
    <h1>{escape_html(post["title"])}</h1>
    <p class="meta">Posted on {posted}</p>

{body_html}

{render_footer(post)}

    <p class="back"><a href="blog.html">← Blog</a> · <a href="index.html">Home</a></p>
  </body>
</html>
"""


def generate_site(root: Path) -> list[str]:
    posts = load_posts(root)
    written = ["blog.html"]
    (root / "blog.html").write_text(render_listing(posts), encoding="utf-8")

    keep = {post_html_name(post["id"]) for post in posts}
    for post in posts:
        name = post_html_name(post["id"])
        (root / name).write_text(render_post_page(post), encoding="utf-8")
        written.append(name)

    for path in root.glob("blog*.html"):
        if POST_FILE_RE.match(path.name) and path.name not in keep:
            path.unlink()
    return written


def save_post(root: Path, raw: dict[str, Any], *, post_id: int | None = None) -> dict[str, Any]:
    incoming = dict(raw)
    if post_id is None:
        incoming["id"] = next_post_id(root)
    else:
        incoming["id"] = post_id
        if not post_json_path(root, post_id).exists():
            raise BlogError(f"Post {post_id} does not exist.")
    post = normalize_post(incoming)
    write_post(root, post)
    generate_site(root)
    return post


def delete_post(root: Path, post_id: int) -> None:
    path = post_json_path(root, post_id)
    if not path.exists():
        raise BlogError(f"Post {post_id} does not exist.")
    path.unlink()
    html_path = root / post_html_name(post_id)
    if html_path.exists():
        html_path.unlink()
    generate_site(root)


def preview_payload(raw: dict[str, Any]) -> dict[str, Any]:
    draft = dict(raw)
    draft.setdefault("id", 1)
    post = normalize_post(draft, require_id=True)
    return {
        "post": post,
        "html": render_markdown(post["body"]),
        "postedOn": format_posted_on(post["date"]),
        "page": render_post_page(post),
    }


class BlogRequestHandler(SimpleHTTPRequestHandler):
    root: Path = ROOT

    def log_message(self, format: str, *args: Any) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), format % args))

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        if path in {"/", "/index.html"}:
            self._send_file(EDITOR_DIR / "index.html", "text/html; charset=utf-8")
            return
        if path == "/editor.css":
            self._send_file(EDITOR_DIR / "editor.css", "text/css; charset=utf-8")
            return
        if path == "/editor.js":
            self._send_file(EDITOR_DIR / "editor.js", "text/javascript; charset=utf-8")
            return
        if path == "/style.css":
            self._send_file(self.root / "style.css", "text/css; charset=utf-8")
            return
        if path == "/api/posts":
            self._send_json(200, {"posts": load_posts(self.root)})
            return
        match = re.fullmatch(r"/api/posts/(\d+)", path)
        if match:
            post_id = int(match.group(1))
            json_path = post_json_path(self.root, post_id)
            if not json_path.exists():
                self._send_json(404, {"error": f"Post {post_id} does not exist."})
                return
            raw = json.loads(json_path.read_text(encoding="utf-8"))
            self._send_json(200, {"post": normalize_post(raw)})
            return
        if path.startswith("/site/"):
            self._serve_site_file(path[len("/site/") :])
            return
        self._send_json(404, {"error": "Not found."})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            payload = self._read_json()
            if path == "/api/posts":
                post = save_post(self.root, payload)
                self._send_json(201, {"post": post})
                return
            if path == "/api/preview":
                self._send_json(200, preview_payload(payload))
                return
            if path == "/api/shutdown":
                self._send_json(200, {"ok": True})
                threading.Thread(target=shutdown_server, args=(self.server,), daemon=True).start()
                return
        except BlogError as exc:
            self._send_json(400, {"error": str(exc)})
            return
        except json.JSONDecodeError:
            self._send_json(400, {"error": "Request body must be JSON."})
            return
        self._send_json(404, {"error": "Not found."})

    def do_PUT(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        match = re.fullmatch(r"/api/posts/(\d+)", path)
        if not match:
            self._send_json(404, {"error": "Not found."})
            return
        try:
            payload = self._read_json()
            post = save_post(self.root, payload, post_id=int(match.group(1)))
            self._send_json(200, {"post": post})
        except BlogError as exc:
            self._send_json(400, {"error": str(exc)})
        except json.JSONDecodeError:
            self._send_json(400, {"error": "Request body must be JSON."})

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        match = re.fullmatch(r"/api/posts/(\d+)", path)
        if not match:
            self._send_json(404, {"error": "Not found."})
            return
        try:
            delete_post(self.root, int(match.group(1)))
            self._send_json(200, {"ok": True})
        except BlogError as exc:
            self._send_json(400, {"error": str(exc)})

    def _serve_site_file(self, relative: str) -> None:
        relative = relative or "index.html"
        if relative.endswith("/"):
            relative += "index.html"
        target = (self.root / relative).resolve()
        try:
            target.relative_to(self.root.resolve())
        except ValueError:
            self._send_json(403, {"error": "Forbidden."})
            return
        if not target.is_file():
            self._send_json(404, {"error": "Not found."})
            return
        content_type = "text/html; charset=utf-8"
        if target.suffix == ".css":
            content_type = "text/css; charset=utf-8"
        elif target.suffix == ".pdf":
            content_type = "application/pdf"
        elif target.suffix == ".js":
            content_type = "text/javascript; charset=utf-8"
        self._send_file(target, content_type)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        if length > MAX_BODY_BYTES:
            raise BlogError("Request body is too large.")
        raw = self.rfile.read(length) if length else b"{}"
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise BlogError("Request body must be a JSON object.")
        return payload

    def _send_file(self, path: Path, content_type: str) -> None:
        if not path.is_file():
            self._send_json(404, {"error": "Not found."})
            return
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


def editor_url(host: str, port: int) -> str:
    return f"http://{host}:{port}/"


def shutdown_server(server: ThreadingHTTPServer) -> None:
    server.shutdown()
    server.server_close()


def editor_already_running(host: str, port: int) -> bool:
    try:
        with urllib.request.urlopen(f"{editor_url(host, port)}api/posts", timeout=0.5) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return False
    return isinstance(payload, dict) and isinstance(payload.get("posts"), list)


def bind_editor_server(
    host: str, port: int, handler: type[BlogRequestHandler]
) -> tuple[ThreadingHTTPServer | None, int]:
    last_error: OSError | None = None
    for candidate in range(port, port + PORT_SEARCH_LIMIT):
        try:
            return ThreadingHTTPServer((host, candidate), handler), candidate
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
            last_error = exc
            if candidate == port and editor_already_running(host, port):
                return None, port
    raise BlogError(
        f"Ports {port}-{port + PORT_SEARCH_LIMIT - 1} are already in use."
    ) from last_error


def serve(root: Path, host: str, port: int, open_browser: bool) -> None:
    handler = type("BoundBlogRequestHandler", (BlogRequestHandler,), {"root": root})
    server, bound_port = bind_editor_server(host, port, handler)
    url = editor_url(host, bound_port)
    if server is None:
        print(f"Blog editor is already running at {url}")
        if open_browser:
            webbrowser.open(url)
        return
    if bound_port != port:
        print(f"Port {port} is in use, so the editor started on port {bound_port}.")
    print(f"Blog editor running at {url}")
    print(f"Site preview running at {url}site/")
    print("Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    else:
        print("Stopped.")
    finally:
        server.server_close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Create and publish blog entries for this site.")
    parser.add_argument(
        "command",
        nargs="?",
        default="serve",
        choices=["serve", "generate"],
        help="serve the local editor, or generate HTML from posts/",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--root", type=Path, default=ROOT)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = args.root.resolve()
    try:
        if args.command == "generate":
            files = generate_site(root)
            print("Wrote " + ", ".join(files))
            return 0
        serve(root, args.host, args.port, open_browser=not args.no_browser)
        return 0
    except BlogError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
