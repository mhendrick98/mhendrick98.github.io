#!/usr/bin/env python3
"""Tests for the local blog editor and generator."""

from __future__ import annotations

import json
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import blog  # noqa: E402


def sample_post(**overrides):
    post = {
        "id": 1,
        "title": "Hello World!",
        "pageTitle": "Hello World!",
        "date": "2018-06-29",
        "excerpt": "The first weekly entry.",
        "mediumUrl": "https://medium.com/example",
        "body": "Hello! My name is Mike.\n\nThis is *important*.",
    }
    post.update(overrides)
    return post


class MarkdownTests(unittest.TestCase):
    def test_paragraphs_emphasis_and_links(self):
        html = blog.render_markdown(
            'See [Hyper](https://hyper.is/) and **this**.\n\nA second paragraph with *emphasis*.'
        )
        self.assertIn('<a href="https://hyper.is/">Hyper</a>', html)
        self.assertIn("<strong>this</strong>", html)
        self.assertIn("<em>emphasis</em>", html)
        self.assertIn("<p>A second paragraph with <em>emphasis</em>.</p>", html)

    def test_lists_headings_and_code(self):
        html = blog.render_markdown(
            "## Notes\n\n- one\n- two\n\n1. first\n2. second\n\n```\nprint(1)\n```"
        )
        self.assertIn("<h2>Notes</h2>", html)
        self.assertIn("<li>one</li>", html)
        self.assertIn("<li>first</li>", html)
        self.assertIn("<pre><code>print(1)</code></pre>", html)

    def test_escapes_html_and_blocks_unsafe_links(self):
        html = blog.render_markdown('<script>alert(1)</script>\n\n[bad](javascript:alert(1))')
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertNotIn('href="javascript:alert(1)"', html)

    def test_default_excerpt_uses_first_paragraph(self):
        excerpt = blog.default_excerpt("Hello **world**.\n\nMore text.")
        self.assertEqual(excerpt, "Hello world.")


class SiteGenerationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "posts").mkdir()
        (self.root / "style.css").write_text("body { color: #111; }\n", encoding="utf-8")
        blog.write_post(self.root, blog.normalize_post(sample_post()))
        blog.write_post(
            self.root,
            blog.normalize_post(
                sample_post(
                    id=2,
                    title="Second post",
                    pageTitle="Second",
                    date="2018-07-11",
                    excerpt="Later post.",
                    body="Later body.",
                    mediumUrl="",
                )
            ),
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_generate_writes_listing_and_pages(self):
        files = blog.generate_site(self.root)
        self.assertEqual(files[0], "blog.html")
        listing = (self.root / "blog.html").read_text(encoding="utf-8")
        self.assertIn('href="blog2.html"', listing)
        self.assertIn("Posted on July 11, 2018", listing)
        self.assertLess(listing.index("Second post"), listing.index("Hello World!"))

        page = (self.root / "blog1.html").read_text(encoding="utf-8")
        self.assertIn("<h1>Hello World!</h1>", page)
        self.assertIn("Posted on June 29, 2018", page)
        self.assertIn("<em>important</em>", page)
        self.assertIn("https://medium.com/example", page)

        second = (self.root / "blog2.html").read_text(encoding="utf-8")
        self.assertIn("Email", second)
        self.assertNotIn("Medium", second)

    def test_save_and_delete_update_files(self):
        created = blog.save_post(
            self.root,
            {
                "title": "Third post",
                "date": "2026-12-22",
                "body": "A new entry about the site.",
            },
        )
        self.assertEqual(created["id"], 3)
        self.assertTrue((self.root / "blog3.html").exists())
        listing = (self.root / "blog.html").read_text(encoding="utf-8")
        self.assertIn("Third post", listing)
        self.assertIn("A new entry about the site.", listing)

        blog.delete_post(self.root, 3)
        self.assertFalse((self.root / "posts" / "blog3.json").exists())
        self.assertFalse((self.root / "blog3.html").exists())
        listing = (self.root / "blog.html").read_text(encoding="utf-8")
        self.assertNotIn("Third post", listing)

    def test_rejects_invalid_posts(self):
        with self.assertRaises(blog.BlogError):
            blog.normalize_post(sample_post(title=""))
        with self.assertRaises(blog.BlogError):
            blog.normalize_post(sample_post(date="2018-13-40"))
        with self.assertRaises(blog.BlogError):
            blog.normalize_post(sample_post(mediumUrl="javascript:alert(1)"))


class EditorApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "posts").mkdir()
        (self.root / "style.css").write_text("body { color: #111; }\n", encoding="utf-8")
        (self.root / "index.html").write_text("<h1>Home</h1>\n", encoding="utf-8")
        blog.write_post(self.root, blog.normalize_post(sample_post()))
        blog.generate_site(self.root)

        handler = type("TestHandler", (blog.BlogRequestHandler,), {"root": self.root})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        if self.thread.is_alive():
            self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=1)
        self.temp.cleanup()

    def request(self, path, method="GET", payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self.base + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request) as response:
                body = response.read()
                content_type = response.headers.get("Content-Type", "")
                parsed = json.loads(body.decode("utf-8")) if "json" in content_type else body
                return response.status, parsed
        except urllib.error.HTTPError as exc:
            body = exc.read()
            parsed = json.loads(body.decode("utf-8"))
            return exc.code, parsed

    def test_editor_and_site_preview_are_served(self):
        status, body = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Blog editor", body)
        status, body = self.request("/site/blog.html")
        self.assertEqual(status, 200)
        self.assertIn(b"Hello World!", body)

    def test_create_edit_and_delete_through_api(self):
        status, payload = self.request(
            "/api/posts",
            method="POST",
            payload={
                "title": "API post",
                "date": "2026-12-22",
                "body": "Created from the editor.",
            },
        )
        self.assertEqual(status, 201)
        post_id = payload["post"]["id"]
        self.assertEqual(post_id, 2)

        status, payload = self.request(
            f"/api/posts/{post_id}",
            method="PUT",
            payload={
                "title": "Updated API post",
                "date": "2026-12-22",
                "body": "Edited from the editor.",
                "excerpt": "Edited excerpt.",
            },
        )
        self.assertEqual(status, 200)
        page = (self.root / f"blog{post_id}.html").read_text(encoding="utf-8")
        self.assertIn("Updated API post", page)
        listing = (self.root / "blog.html").read_text(encoding="utf-8")
        self.assertIn("Edited excerpt.", listing)

        status, payload = self.request(f"/api/posts/{post_id}", method="DELETE")
        self.assertEqual(status, 200)
        self.assertFalse((self.root / f"blog{post_id}.html").exists())

    def test_preview_and_validation_errors(self):
        status, payload = self.request(
            "/api/preview",
            method="POST",
            payload={
                "title": "Preview",
                "date": "2026-12-22",
                "body": "Look at **this**.",
            },
        )
        self.assertEqual(status, 200)
        self.assertIn("<strong>this</strong>", payload["html"])
        self.assertIn("Posted on December 22, 2026", payload["page"])

        status, payload = self.request("/api/posts", method="POST", payload={"title": ""})
        self.assertEqual(status, 400)
        self.assertIn("Title is required.", payload["error"])

    def test_shutdown_stops_the_editor_server(self):
        status, body = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Stop editor", body)

        status, payload = self.request("/api/shutdown", method="POST", payload={})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.thread.join(timeout=2)
        self.assertFalse(self.thread.is_alive())
        port = self.server.server_address[1]
        deadline = time.time() + 2
        while True:
            try:
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1", port))
                break
            except OSError:
                if time.time() > deadline:
                    raise
                time.sleep(0.05)


class PortBindTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "posts").mkdir()
        (self.root / "style.css").write_text("body { color: #111; }\n", encoding="utf-8")
        blog.write_post(self.root, blog.normalize_post(sample_post()))
        blog.generate_site(self.root)
        self.servers: list[ThreadingHTTPServer] = []
        self.threads: list[threading.Thread] = []

    def tearDown(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()
        for thread in self.threads:
            thread.join(timeout=1)
        self.temp.cleanup()

    def start_editor(self, port: int) -> ThreadingHTTPServer:
        handler = type("TestHandler", (blog.BlogRequestHandler,), {"root": self.root})
        server = ThreadingHTTPServer(("127.0.0.1", port), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.servers.append(server)
        self.threads.append(thread)
        return server

    def free_port(self) -> int:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    def test_reuses_running_editor(self):
        port = self.free_port()
        self.start_editor(port)
        handler = type("TestHandler", (blog.BlogRequestHandler,), {"root": self.root})
        server, bound_port = blog.bind_editor_server("127.0.0.1", port, handler)
        self.assertIsNone(server)
        self.assertEqual(bound_port, port)
        self.assertTrue(blog.editor_already_running("127.0.0.1", port))

    def test_uses_next_port_when_another_service_owns_the_default(self):
        port = self.free_port()

        class QuietHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"not the editor")

        occupied = ThreadingHTTPServer(("127.0.0.1", port), QuietHandler)
        thread = threading.Thread(target=occupied.serve_forever, daemon=True)
        thread.start()
        self.servers.append(occupied)

        handler = type("TestHandler", (blog.BlogRequestHandler,), {"root": self.root})
        server, bound_port = blog.bind_editor_server("127.0.0.1", port, handler)
        self.assertIsNotNone(server)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.servers.append(server)
        self.threads.append(thread)
        self.assertNotEqual(bound_port, port)
        self.assertGreaterEqual(bound_port, port + 1)


class RepoPostTests(unittest.TestCase):
    def test_existing_posts_are_present_and_generate(self):
        posts = blog.load_posts(ROOT)
        ids = {post["id"] for post in posts}
        self.assertEqual(ids, {1, 2})
        listing = blog.render_listing(posts)
        self.assertIn("Hello World!", listing)
        self.assertIn("Hyper 2, and why having an aesthetically pleasing Terminal", listing)


if __name__ == "__main__":
    unittest.main()
