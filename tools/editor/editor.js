const state = {
  posts: [],
  currentId: null,
  dirty: false,
  previewTimer: null,
};

const els = {
  list: document.getElementById("post-list"),
  form: document.getElementById("post-form"),
  title: document.getElementById("title"),
  pageTitle: document.getElementById("pageTitle"),
  date: document.getElementById("date"),
  excerpt: document.getElementById("excerpt"),
  mediumUrl: document.getElementById("mediumUrl"),
  body: document.getElementById("body"),
  status: document.getElementById("status"),
  preview: document.getElementById("preview"),
  previewLink: document.getElementById("preview-link"),
  deleteButton: document.getElementById("delete-post"),
  newButton: document.getElementById("new-post"),
  stopButton: document.getElementById("stop-editor"),
};

function todayIso() {
  const now = new Date();
  const offset = now.getTimezoneOffset() * 60000;
  return new Date(now.getTime() - offset).toISOString().slice(0, 10);
}

function setStatus(message, isError = false) {
  els.status.textContent = message;
  els.status.style.color = isError ? "#8a2b2b" : "";
}

function formPayload() {
  return {
    title: els.title.value,
    pageTitle: els.pageTitle.value,
    date: els.date.value,
    excerpt: els.excerpt.value,
    mediumUrl: els.mediumUrl.value,
    body: els.body.value,
  };
}

function fillForm(post) {
  els.title.value = post?.title || "";
  els.pageTitle.value = post?.pageTitle && post.pageTitle !== post.title ? post.pageTitle : post?.pageTitle || "";
  els.date.value = post?.date || todayIso();
  els.excerpt.value = post?.excerpt || "";
  els.mediumUrl.value = post?.mediumUrl || "";
  els.body.value = post?.body || "";
  state.currentId = post?.id ?? null;
  state.dirty = false;
  els.deleteButton.hidden = !state.currentId;
  els.previewLink.href = state.currentId ? `/site/blog${state.currentId}.html` : "/site/blog.html";
  renderList();
  schedulePreview();
}

function renderList() {
  els.list.innerHTML = "";
  if (!state.posts.length) {
    const empty = document.createElement("li");
    empty.textContent = "No posts yet.";
    els.list.appendChild(empty);
    return;
  }
  for (const post of state.posts) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = post.id === state.currentId ? "active" : "";
    button.innerHTML = `<span class="post-title"></span><span class="post-meta"></span>`;
    button.querySelector(".post-title").textContent = post.title;
    button.querySelector(".post-meta").textContent = post.date;
    button.addEventListener("click", () => selectPost(post.id));
    item.appendChild(button);
    els.list.appendChild(item);
  }
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const payload = await response.json();
  if (!response.ok) {
    throw new Error(payload.error || "Request failed.");
  }
  return payload;
}

async function loadPosts(selectId = state.currentId) {
  const payload = await api("/api/posts");
  state.posts = payload.posts;
  if (selectId) {
    const selected = state.posts.find((post) => post.id === selectId);
    if (selected) {
      fillForm(selected);
      return;
    }
  }
  if (state.posts.length) {
    fillForm(state.posts[0]);
  } else {
    fillForm(null);
  }
}

function confirmDiscard() {
  return !state.dirty || window.confirm("Discard unsaved changes?");
}

async function selectPost(postId) {
  if (postId === state.currentId || !confirmDiscard()) {
    return;
  }
  const payload = await api(`/api/posts/${postId}`);
  fillForm(payload.post);
}

function startNewPost() {
  if (!confirmDiscard()) {
    return;
  }
  fillForm(null);
  setStatus("New post. Save to add it to the site.");
  els.title.focus();
}

function schedulePreview() {
  window.clearTimeout(state.previewTimer);
  state.previewTimer = window.setTimeout(updatePreview, 200);
}

async function updatePreview() {
  const payload = formPayload();
  if (!payload.title.trim() || !payload.body.trim() || !payload.date) {
    els.preview.srcdoc = "<p style='font-family: Georgia, serif; padding: 1rem;'>Add a title, date, and body to preview the post.</p>";
    return;
  }
  try {
    const preview = await api("/api/preview", {
      method: "POST",
      body: JSON.stringify({ id: state.currentId || 1, ...payload }),
    });
    els.preview.srcdoc = preview.page.replace(
      'href="style.css"',
      'href="/style.css"',
    );
  } catch (error) {
    els.preview.srcdoc = `<p style="font-family: Georgia, serif; padding: 1rem;">${error.message}</p>`;
  }
}

async function savePost(event) {
  event.preventDefault();
  const payload = formPayload();
  try {
    const result = state.currentId
      ? await api(`/api/posts/${state.currentId}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        })
      : await api("/api/posts", {
          method: "POST",
          body: JSON.stringify(payload),
        });
    await loadPosts(result.post.id);
    setStatus(`Saved ${`blog${result.post.id}.html`} and updated blog.html. Commit and push to publish.`);
  } catch (error) {
    setStatus(error.message, true);
  }
}

function showStoppedScreen() {
  document.body.innerHTML = `
    <main class="stopped">
      <h1>Editor stopped</h1>
      <p>The local blog editor is no longer running. You can close this tab.</p>
      <p>Start it again with <code>python3 tools/blog.py</code>.</p>
    </main>
  `;
}

async function stopEditor() {
  if (state.dirty && !window.confirm("You have unsaved changes. Stop the editor anyway?")) {
    return;
  }
  try {
    await api("/api/shutdown", { method: "POST", body: "{}" });
  } catch (error) {
    // The server may close the connection as it exits.
  }
  state.dirty = false;
  showStoppedScreen();
}

async function deleteCurrentPost() {
  if (!state.currentId) {
    return;
  }
  const post = state.posts.find((item) => item.id === state.currentId);
  if (!window.confirm(`Delete "${post?.title || "this post"}"? This removes the post from the site files.`)) {
    return;
  }
  try {
    await api(`/api/posts/${state.currentId}`, { method: "DELETE" });
    state.currentId = null;
    state.dirty = false;
    await loadPosts(null);
    setStatus("Deleted the post and updated blog.html.");
  } catch (error) {
    setStatus(error.message, true);
  }
}

for (const field of [els.title, els.pageTitle, els.date, els.excerpt, els.mediumUrl, els.body]) {
  field.addEventListener("input", () => {
    state.dirty = true;
    schedulePreview();
  });
}

els.form.addEventListener("submit", savePost);
els.newButton.addEventListener("click", startNewPost);
els.deleteButton.addEventListener("click", deleteCurrentPost);
els.stopButton.addEventListener("click", stopEditor);
window.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
    event.preventDefault();
    els.form.requestSubmit();
  }
});
window.addEventListener("beforeunload", (event) => {
  if (state.dirty) {
    event.preventDefault();
    event.returnValue = "";
  }
});

loadPosts().catch((error) => setStatus(error.message, true));
