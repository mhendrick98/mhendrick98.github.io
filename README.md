# mhendrick98.github.io

Personal site for Michael Hendrick. Plain HTML and CSS, deployed via GitHub Pages at [www.mhendrick.com](https://www.mhendrick.com).

## Structure

- `index.html` — home page
- `projects.html`, `research.html`, `workshops.html`, `blog.html` — content pages
- `blog1.html`, `blog2.html`, … — generated blog posts
- `posts/` — blog post source files used by the editor
- `tools/blog.py` — local blog editor and HTML generator
- `style.css` — shared stylesheet
- `assets/` — resume and research PDFs

## Local preview

```bash
python3 -m http.server 8000
```

Then open http://localhost:8000

## Writing blog posts

Start the local editor from the repo root:

```bash
python3 tools/blog.py
```

Then open the URL printed by the command. The default is http://127.0.0.1:8765. If that port is already serving this editor, the command reopens it. If the port is taken by something else, the editor starts on the next free port.

When you are done, click **Stop editor** in the top bar. That shuts down the local server so the port is free the next time you start it. You can also stop it with Ctrl+C in the terminal.

Use the editor to create, edit, preview, or delete posts. Saving writes:

- `posts/blogN.json` — the editable source
- `blogN.html` — the public post page
- `blog.html` — the blog listing, newest first

The body uses Markdown: blank lines for paragraphs, `**bold**`, `*italic*`, `[links](https://example.com)`, lists, `##` headings, and fenced code blocks.

You can also regenerate the HTML without opening the editor:

```bash
python3 tools/blog.py generate
```

Commit the updated `posts/` files and generated HTML, then push to publish on GitHub Pages.

`blog.html` and `blogN.html` are generated. Edit posts in the local editor or in `posts/`, then regenerate.

## Assets

If PDF links 404, add these files to `assets/`:

- `MichaelHendrickResumeFall2020Final.pdf`
- `CS591A1___Data_Systems_Architectures.pdf`
