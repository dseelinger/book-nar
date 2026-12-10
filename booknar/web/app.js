"use strict";

const POLL_MS = 2000;
const $ = (id) => document.getElementById(id);
const VIEWS = ["library", "listen", "voice", "add-view"];
let books = [];

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined && text !== null) e.textContent = String(text);
  if (cls) e.className = cls;
  return e;
}

async function api(method, path, body) {
  const init = { method, headers: {} };
  if (method !== "GET") {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body || {});
  }
  return answer(await fetch(path, init));
}

async function answer(r) {
  const type = r.headers.get("Content-Type") || "";
  const data = type.startsWith("application/json") ? await r.json() : await r.text();
  if (!r.ok) {
    const error = new Error(typeof data === "string" ? data.trim() : r.statusText);
    error.status = r.status;
    throw error;
  }
  return data;
}

function notice(message) {
  const n = $("notice");
  n.textContent = message || "";
  n.hidden = !message;
}

function number(n) {
  return n === null || n === undefined ? "–" : Number(n).toLocaleString("en-US");
}

const STATES = {
  idle: "Idle",
  running: "Running",
  waiting: "Waiting for a guarded program to exit",
  pausing: "Pausing: finishing the batch in progress",
  stopping: "Stopping",
  paused: "Paused",
  stopped: "Stopped",
  failed: "Failed",
};

function showStatus(s) {
  let state = STATES[s.state] || s.state;
  let cls = "";
  if (s.state === "idle" && !s.running) state = "Idle: press Resume to run the queue";
  if (s.guarded && s.guarded.length) {
    const running = s.guarded.map(g => `${g.program} running${g.since ? ` since ${g.since}` : ""}`).join(", ");
    if (s.state === "waiting") state = `Paused, ${running}`;
    else if (s.state === "running") state = `Running. ${running}: the worker stops before its next batch`;
    else state = `${state}. ${running}`;
    cls = "warn";
  }
  if (s.state === "failed") {
    state += s.error ? `: ${s.error}` : "";
    cls = "bad";
  }
  $("state").textContent = state;
  $("state").className = "state " + cls;

  const p = s.progress;
  $("book").textContent = s.job ? s.job.title : "";
  const active = ["running", "waiting", "pausing", "stopping"].includes(s.state);
  const designing = s.job && s.job.kind === "design";
  const attributing = s.job && s.job.kind === "speakers";
  $("chapter").textContent = p ? `${p.chapter} ${p.title}`
    : designing && active ? `designing ${s.job.seeds.length} ${s.job.language} voices`
    : attributing && active ? "finding who speaks each line" : (active ? "starting" : "");
  $("chapter-count").textContent = p ? `${number(p.chapter_done)} / ${number(p.chapter_total)}` : "–";
  const run = p || s.plan;
  $("run-count").textContent = run ? `${number(run.run_done)} / ${number(run.run_total)}` : "–";
  $("realtime").textContent = p ? `${p.x_realtime_text}×` : "–";
  $("wps").textContent = p ? p.words_per_second_text : "–";
  $("eta").textContent = p && p.eta_text ? p.eta_text : "–";
  $("batch-size").textContent = s.batch_size || "–";
  const g = s.gpu;
  $("gpu").textContent = !g ? "–" : g.error ? "unknown" : `${number(g.free_mb)} MB`;
  $("gpu").title = g && g.error ? g.error : g ? `${number(g.used_mb)} of ${number(g.total_mb)} MB in use` : "";
  $("line").textContent = p && p.line ? p.line : "";

  const log = $("log");
  const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 4;
  log.textContent = (s.log || []).join("\n");
  if (atEnd) log.scrollTop = log.scrollHeight;

  $("stop").disabled = !active || s.state === "stopping";
  showFolder(s);
  showSetup(s.setup);
}

const SETUP_STATES = {
  running: "Setting up narration",
  stopping: "Stopping",
  stopped: "Stopped. Press Set up narration to carry on.",
  failed: "Setup failed. The log says why; fix that, then press Set up narration.",
  done: "Narration is set up.",
};

// The Set up narration panel: shown while setup is needed or a run is going.
function showSetup(setup) {
  const running = !!setup && ["running", "stopping"].includes(setup.state);
  $("setup").hidden = !setup || !(setup.needed || running);
  if (!setup) return;
  setText($("setup-folder"), setup.folder);
  const state = $("setup-state");
  state.textContent = SETUP_STATES[setup.state] || "";
  state.className = "state " + (setup.state === "failed" ? "bad" : "");
  const log = $("setup-log");
  const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 4;
  setText(log, (setup.log || []).join("\n"));
  log.hidden = !(setup.log || []).length;
  if (atEnd) log.scrollTop = log.scrollHeight;
  $("setup-start").hidden = running;
  $("setup-stop").hidden = !running;
  $("setup-stop").disabled = setup.state === "stopping";
}

// The books folder in use, and what the page says when another is saved for the next start.
function showFolder(s) {
  const folder = s.books_folder;
  const saved = s.saved_books_folder;
  $("folder").hidden = !folder;
  library.savedFolder = saved || folder;
  library.folder = folder;
  setText($("folder-path"), folder || "");
  const pending = !!saved && saved !== folder;
  setText($("folder-restart"), pending ? `book-nar uses ${saved} after it restarts. The books in ${folder} stay `
    + "there; to keep using them, move them while book-nar is stopped." : "");
  $("folder-restart").hidden = !pending;
}

function setupFolder() {
  const close = () => { $("folder-form").hidden = true; };
  $("folder-change").onclick = () => {
    $("folder-form").hidden = false;
    $("folder-input").value = library.savedFolder || "";
    $("folder-input").select();
  };
  $("folder-cancel").onclick = close;
  $("folder-form").addEventListener("submit", (event) => {
    event.preventDefault();
    change(async () => {
      await api("POST", "/api/books-folder", { folder: $("folder-input").value });
      close();
    });
  });
}

// Library: the narration card and one card per book.

const COVERS = 6;
// now, books: what each was last drawn from, so an unchanged poll leaves buttons and focus alone.
const library = { now: null, books: null, refreshing: null, again: false, offline: false };
// quitting: the server has said it is quitting, so a failed request afterwards is expected.
const app = { active: false, quitting: false };

function cover(title, author, box) {
  let hash = 0;
  for (const c of `${title}\n${author}`) hash = (hash * 31 + c.codePointAt(0)) >>> 0;
  box.className = `cover cover-${hash % COVERS}`;
  box.replaceChildren(el("span", title, "cover-title"), el("span", author, "cover-author"));
  return box;
}

function button(text, action, cls) {
  const b = el("button", text, cls);
  b.type = "button";
  b.onclick = action;
  return b;
}

function ordinal(n) {
  const tens = n % 100;
  const suffix = tens > 10 && tens < 14 ? "th" : ["th", "st", "nd", "rd"][n % 10] || "th";
  return `${n}${suffix}`;
}

function lengthText(seconds) {
  const minutes = Math.round(seconds / 60);
  const h = Math.floor(minutes / 60);
  return h ? `${h} h ${minutes % 60} min` : `${minutes} min`;
}

// The job the card is about: the running one, else the failed one, else the first narration job.
function cardJob(s, q) {
  const find = (id) => q.jobs.find((j) => j.id === id);
  return find(q.active) || (s.state === "failed" && s.job && find(s.job.id))
    || q.jobs.find((j) => j.kind !== "design") || q.jobs[0];
}

function showNow(s, q, books) {
  const job = cardJob(s, q);
  const p = job && s.progress && s.job && s.job.id === job.id ? s.progress : null;
  const data = job ? {
    kind: job.kind, title: job.title,
    entry: books.find((b) => b.book === job.book) || null,
    state: s.state === "idle" && s.running ? "running" : s.state,
    error: s.error, guarded: (s.guarded || []).map((g) => g.program), started: s.running,
    progress: p && { chapter: p.chapter, title: p.title, eta_text: p.eta_text },
  } : null;
  const key = JSON.stringify(data);
  if (key === library.now) return;
  library.now = key;
  $("now").hidden = !data;
  if (!data) return;

  const { entry, state, progress } = data;
  const design = data.kind === "design";
  const speakers = data.kind === "speakers";
  const title = entry ? entry.title : data.title;
  const live = ["running", "waiting", "pausing", "stopping"].includes(state);
  let line = "Narration is paused";
  if (state === "running") {
    line = design ? `Making voice samples for ${title}` : speakers ? "Finding who speaks each line" : "Being narrated now";
  }
  else if (state === "waiting") line = `Waiting for ${data.guarded.join(" and ") || "a guarded program"} to close`;
  else if (state === "pausing" || state === "stopping") line = speakers ? "Pausing after this chapter" : "Pausing after this batch";
  else if (state === "failed") line = data.error || "Narration failed";
  $("now-line").textContent = line;
  $("now-line").className = `now-line ${state === "failed" ? "bad" : live ? "warn" : ""}`;
  cover(title, entry ? entry.author : "", $("now-cover"));
  $("now-title").textContent = title;

  const parts = [];
  if (design) {
    if (!live) parts.push("Voice samples are waiting to be made.");
  } else if (speakers) {
    parts.push(live ? "Gemma reads each chapter and names who speaks each line. It takes about a minute a chapter."
      : "Who speaks each line is waiting to be found.");
  } else {
    if (live && progress) {
      const name = /[.!?]$/.test(progress.title) ? progress.title : `${progress.title}.`;
      const label = /^chapter\b/i.test(name) ? "" : `chapter ${Number(progress.chapter.slice(1))}, `;
      parts.push(`Recording ${label}“${name}”`);
    }
    if (entry) {
      parts.push(`${number(entry.chapters.complete)} of ${number(entry.chapters.total)} chapters are ready to listen to.`);
    }
  }
  $("now-chapters").textContent = parts.join(" ");
  const bar = $("now-bar");
  bar.hidden = design || speakers || !entry;
  if (!bar.hidden) {
    bar.max = Math.max(entry.sentences.total, 1);
    bar.value = entry.sentences.done;
    bar.title = `${number(entry.sentences.done)} of ${number(entry.sentences.total)} sentences`;
  }
  $("now-finish").textContent = !design && !speakers && live && progress && progress.eta_text
    ? `Finishes about ${progress.eta_text}.` : "";

  $("now-listen").hidden = design || !entry || !entry.chapters.complete;
  $("now-listen").onclick = () => openListen(entry.book);
  $("pause").hidden = !(state === "waiting" || (state === "running" && (!design || data.started)));
  $("start").hidden = live;
}

function bookCard(b, queued, q) {
  const card = el("article", null, "book");
  const total = b.chapters.total;
  const ready = `${number(b.chapters.complete)} of ${number(total)} ready`;
  const listenButton = () => button("Listen", () => openListen(b.book), "link-button");
  const voiceButton = (text) => button(text, () => showView("voice", b.book), "link-button");
  const narrateButton = (text) => button(text, () => change(async () => {
    await api("POST", "/api/queue", { book: b.book, chapters: pickedChapters(b.book) });
    forgetChapters(b.book);
    await api("POST", "/api/start");
  }), "link-button");
  const rank = queued.indexOf(b);
  let status;
  let kind = "";
  const actions = [];
  if (!b.has_narrator) {
    status = "Needs a voice";
    kind = "voice";
    actions.push(voiceButton("Choose a voice"));
  } else if (b.active) {
    status = `Narrating · ${ready}`;
    kind = "warn";
    actions.push(listenButton());
  } else {
    if (b.queue) {
      status = rank === queued.findIndex((x) => !x.active) ? "Up next" : `In line, ${ordinal(rank + 1)}`;
      if (b.chapters.complete) actions.push(listenButton());
    } else if (total && b.chapters.complete === total) {
      // Every chapter has audio; sentences.done counts only those in the current narrator's voice.
      if (b.sentences.done < b.sentences.total) {
        status = "New voice not recorded";
        actions.push(listenButton(), narrateButton("Narrate in the new voice"));
      } else {
        status = `Ready · ${lengthText(b.chapters.duration_s)}`;
        kind = "good";
        actions.push(listenButton());
      }
    } else {
      status = ready;
      if (b.chapters.complete) actions.push(listenButton());
      actions.push(narrateButton("Narrate the rest"));
    }
    actions.push(voiceButton("Change voice"));
  }
  if (!b.active) actions.push(button("Delete", () => deleteBook(b), "link-button danger"));
  const art = cover(b.title, b.author, el("div"));
  art.setAttribute("aria-hidden", "true");
  const row = el("div", null, "book-actions");
  row.append(...actions);
  card.append(art, el("h3", b.title), el("p", b.author, "muted"), el("p", status, `status ${kind}`), row);

  if (b.queue) {
    // A book moves by putting the later book's first job where the earlier book's first job is.
    const swap = (later, earlier) => () => change(
      () => api("POST", `/api/queue/${later.queue.job}/move`, { index: earlier.queue.position - 1 }));
    const up = button("Move up", rank > 0 ? swap(b, queued[rank - 1]) : null);
    up.disabled = rank === 0;
    const down = button("Move down", rank < queued.length - 1 ? swap(queued[rank + 1], b) : null);
    down.disabled = rank === queued.length - 1;
    const controls = el("div", null, "queue-controls");
    controls.append(up, down);
    if (!b.active) {
      controls.append(button("Remove from queue", () => change(async () => {
        for (const job of q.jobs.filter((j) => j.book === b.book)) await api("DELETE", `/api/queue/${job.id}`);
      }), "danger"));
    }
    card.append(controls);
  }
  return card;
}

function deleteBook(b) {
  const queued = b.queue ? " The book is also taken out of the queue." : "";
  if (!confirm(`Delete “${b.title}”? Its folder, ${b.book}, is removed from the books folder with the book’s text, `
    + `its voice and every chapter narrated so far.${queued} This cannot be undone.`)) return;
  change(async () => {
    await api("DELETE", `/api/books/${encodeURIComponent(b.book)}`);
    forgetBook(b.book);
  });
}

// Drops what the page keeps about a deleted book: its chapter picks, its place and the views open on it.
function forgetBook(book) {
  forgetChapters(book);
  if (savedPosition().book === book) localStorage.removeItem(POSITION);
  if (voice.book === book) voice.book = null;
  if (listen.book !== book) return;
  Object.assign(listen, {
    book: null, contents: null, chapter: null, sentences: [], current: -1, resume: null, heard: false,
  });
  listen.opens++;
  listen.loads++;
  const audio = $("audio");
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
  $("listen-text").replaceChildren();
  showBook();
  sync();
}

function showLibrary(q, books) {
  const key = JSON.stringify([books, q.jobs.map((j) => [j.id, j.book])]);
  if (key === library.books) return;
  library.books = key;
  const queued = books.filter((b) => b.queue);
  const add = button("+ Add a book", () => showView("add-view"), "add-card");
  $("books-grid").replaceChildren(...books.map((b) => bookCard(b, queued, q)), add);
}

// One refresh runs at a time; a call made during one makes it poll again before it resolves.
function refresh() {
  if (library.refreshing) {
    library.again = true;
    return library.refreshing;
  }
  library.refreshing = (async () => {
    do {
      library.again = false;
      await poll();
    } while (library.again);
    library.refreshing = null;
  })();
  return library.refreshing;
}

async function poll() {
  try {
    const visible = !$("library").hidden;
    const [s, q, view] = await Promise.all([api("GET", "/api/status"), api("GET", "/api/queue"),
      visible ? api("GET", "/api/library") : null]);
    showStatus(s);
    if (view) {
      showNow(s, q, view.books);
      showLibrary(q, view.books);
    }
    if (library.offline) notice("");
    library.offline = false;
    app.active = q.active !== null;
    showQuitting(!!s.quitting);
  } catch (e) {
    library.offline = true;
    $("quit").disabled = app.quitting;
    notice(app.quitting ? "book-nar has quit. Start it again from its shortcut."
      : `The server is not answering: ${e.message}`);
  }
}

function showQuitting(quitting) {
  if (quitting) notice("book-nar quits when the batch in progress is finished.");
  else if (app.quitting) notice("");
  app.quitting = quitting;
  $("quit").disabled = quitting;
}

async function quit() {
  if (app.active && !confirm("A job is running. Quit after its batch? Narration stays paused until you press Resume.")) {
    return;
  }
  await change(async () => {
    await api("POST", "/api/quit");
    app.quitting = true;
  });
}

async function change(action) {
  try {
    await action();
    notice("");
  } catch (e) {
    notice(e.message);
  }
  await refresh();
}

async function loadBooks() {
  try {
    books = (await api("GET", "/api/books")).books;
  } catch (e) {
    books = [];
  }
  const list = $("books");
  list.replaceChildren(...books.map((b) => {
    const o = el("option");
    o.value = b.book;
    o.textContent = `${b.title}, ${b.author}`;
    return o;
  }));
  showContents();
}

function showContents() {
  const b = books.find((x) => x.book === $("add-book").value.trim());
  $("contents").hidden = !b;
  if (!b) return;
  $("contents-title").textContent = b.title;
  $("contents-list").replaceChildren(...b.chapters.map((c) => {
    const li = el("li", `${c.title} (${number(c.sentences)} sentences)`);
    if (c.front_matter) li.className = "front";
    return li;
  }));
}

function showView(name, book) {
  for (const tab of document.querySelectorAll(".tab")) {
    tab.setAttribute("aria-pressed", String(tab.dataset.view === name));
  }
  for (const view of document.querySelectorAll(".view")) view.hidden = view.id !== name;
  showListenHead();
  history.replaceState(null, "", name === "library" ? location.pathname
    : name === "voice" && book ? `#voice/${book}` : `#${name}`);
  if (name !== "voice") stopSample();
  window.scrollTo(0, 0);
  if (name === "library") refresh();
  if (name === "add-view") loadBooks();
  if (name === "listen") enterListen(book);
  if (name === "voice") loadVoice(book);
}

function openListen(book) {
  showView("listen", book);
}

// The pinned book title, shown on Now playing once a book is open.
function showListenHead() {
  $("listen-head").hidden = $("listen").hidden || !$("listen-title").textContent;
}

document.addEventListener("DOMContentLoaded", () => {
  const top = $("top");
  new ResizeObserver(() => document.documentElement.style.setProperty("--top", `${top.offsetHeight}px`))
    .observe(top);
  for (const tab of document.querySelectorAll(".tab")) tab.onclick = () => showView(tab.dataset.view);
  $("start").onclick = () => change(() => api("POST", "/api/start"));
  $("pause").onclick = () => change(() => api("POST", "/api/pause"));
  $("stop").onclick = () => change(() => api("POST", "/api/stop"));
  $("quit").onclick = quit;
  $("setup-start").onclick = () => {
    if (!confirm(`Download about 11 GB of PyTorch and Qwen3-TTS into ${$("setup-folder").textContent}? `
      + "Its settings.json will then name the Python and the models that setup installs.")) return;
    change(() => api("POST", "/api/setup"));
  };
  $("setup-stop").onclick = () => change(() => api("POST", "/api/setup/stop"));
  $("add-book").addEventListener("input", showContents);
  $("add").addEventListener("submit", (event) => {
    event.preventDefault();
    const job = {
      book: $("add-book").value.trim(),
      chapters: $("add-chapters").value.trim() || null,
    };
    change(async () => {
      await api("POST", "/api/queue", job);
      forgetChapters(job.book);
      if ($("add-chapters").value.trim() === (job.chapters || "")) $("add-chapters").value = "";
      showView("library");
    });
  });
  setupFolder();
  setupUpload();
  setupListen();
  setupVoice();
  const [view, book] = location.hash.slice(1).split("/");
  showView(VIEWS.includes(view) ? view : "library", book);
  setInterval(refresh, POLL_MS);
});

// Add a book: upload a file or pasted text, then choose its chapters.

const MAX_UPLOAD = { txt: 16, epub: 50 }; // MB
const PICKS = "booknar.chapters";
const upload = { source: "file", found: null };

// The chapters checked when a book was added, kept until it is first queued.
function savedPicks() {
  try {
    return JSON.parse(localStorage.getItem(PICKS)) || {};
  } catch (e) {
    return {};
  }
}

function pickKey(book) {
  return `${library.folder || ""}\n${book}`;
}

// A `chapters` value for `/api/queue`, or null for every chapter but front matter.
function pickedChapters(book) {
  return savedPicks()[pickKey(book)] || null;
}

function keepChapters(book, chapters) {
  const picks = savedPicks();
  if (chapters) picks[pickKey(book)] = chapters;
  else delete picks[pickKey(book)];
  localStorage.setItem(PICKS, JSON.stringify(picks));
}

function forgetChapters(book) {
  keepChapters(book, null);
}

function uploadMessage(text) {
  $("upload-message").textContent = text || "";
  $("upload-message").hidden = !text;
}

function chooseSource(source) {
  upload.source = source;
  const paste = source === "paste";
  for (const name of ["file", "paste", "find"]) {
    $(`source-${name}`).setAttribute("aria-pressed", String(name === source));
  }
  $("upload").hidden = source === "find";
  $("find").hidden = source !== "find";
  $("upload-file-label").hidden = paste;
  $("upload-text-label").hidden = !paste;
  uploadMessage("");
  findMessage("");
}

function findMessage(text) {
  $("find-message").textContent = text || "";
  $("find-message").hidden = !text;
}

async function findBooks() {
  const query = new URLSearchParams({
    q: $("find-query").value.trim(),
    language: $("find-language").value.trim(),
    sort: $("find-sort").value,
  });
  const submit = $("find-submit");
  submit.disabled = true;
  submit.textContent = "Searching…";
  findMessage("");
  try {
    const found = await answer(await fetch(`/api/gutenberg?${query}`));
    const shown = found.books.length;
    const count = found.total > shown
      ? `${number(found.total)} books match; the first ${number(shown)} are shown.`
      : `${number(found.total)} ${found.total === 1 ? "book matches" : "books match"}.`;
    findMessage([count, found.warning].filter(Boolean).join(" "));
    $("find-results").replaceChildren(...found.books.map(findRow));
  } catch (e) {
    findMessage(e.message);
  }
  submit.disabled = false;
  submit.textContent = "Search";
}

function findRow(book) {
  const item = el("li", null, "result");
  const add = el("button", "Add", "primary");
  add.type = "button";
  add.onclick = () => addGutenberg(book.number);
  item.append(el("span", `${book.title}, ${book.author || "unknown author"}`, "chapter-name"),
    el("span", `#${book.number}, ${book.language}, ${book.issued}`, "muted"), add);
  return item;
}

async function addGutenberg(bookNumber) {
  const buttons = [...$("find-results").querySelectorAll("button")];
  buttons.forEach((b) => { b.disabled = true; });
  findMessage(`Adding #${bookNumber} from Project Gutenberg…`);
  $("found").hidden = true;
  try {
    const found = await answer(await fetch("/api/gutenberg/add", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ number: bookNumber }),
    }));
    findMessage("");
    showFound(found);
  } catch (e) {
    findMessage(e.message);
  }
  buttons.forEach((b) => { b.disabled = false; });
}

async function addBook() {
  const file = $("upload-file").files[0];
  const text = $("upload-text").value;
  const paste = upload.source === "paste";
  if (paste ? !text.trim() : !file) {
    uploadMessage(paste ? "Paste the book's text first." : "Choose a file first.");
    return;
  }
  // The server refuses these before reading the body, which the browser may report as a failed fetch.
  if (!paste && !/\.(txt|epub)$/i.test(file.name)) {
    uploadMessage("A book is added from a .txt or .epub file.");
    return;
  }
  const body = paste ? new Blob([text]) : file;
  const name = paste ? "pasted.txt" : file.name;
  const most = MAX_UPLOAD[name.split(".").pop().toLowerCase()];
  if (body.size > most * 1024 * 1024) {
    uploadMessage(`A book may be at most ${most} MB.`);
    return;
  }
  const query = new URLSearchParams({
    name,
    title: $("upload-title").value.trim(),
    author: $("upload-author").value.trim(),
  });
  if (paste) query.set("source", "pasted text");
  const submit = $("upload-submit");
  submit.disabled = true;
  submit.textContent = "Adding…";
  uploadMessage("");
  $("found").hidden = true;
  try {
    const found = await answer(await fetch(`/api/books?${query}`, {
      method: "POST", headers: { "Content-Type": "application/octet-stream" }, body,
    }));
    $("upload").reset();
    showFound(found);
  } catch (e) {
    uploadMessage(e.message);
  }
  submit.disabled = false;
  submit.textContent = "Add book";
}

function showFound(found) {
  upload.found = found;
  const count = found.chapters.length;
  $("found-book").textContent = `${found.title}, ${found.author}. Added to the folder ${found.book}.`;
  $("found-figures").textContent = `${number(count)} ${count === 1 ? "chapter" : "chapters"}, `
    + `${number(found.words)} words.`;
  $("found-chapters").replaceChildren(...found.chapters.map((c) => {
    const label = el("label", null, c.front_matter ? "front" : "");
    const box = el("input");
    box.type = "checkbox";
    box.value = c.number;
    box.checked = !c.front_matter;
    box.onchange = pickChapters;
    label.append(box, el("span", c.number, "chapter-number"), el("span", c.title, "chapter-name"),
      el("span", c.front_matter ? "front matter" : `${number(c.words)} words`, "muted"));
    return label;
  }));
  pickChapters();
  $("found").hidden = false;
  $("found-heading").focus();
}

// Saves the checked chapters; the usual choice, all but front matter, is saved as nothing.
function pickChapters() {
  const checked = [...$("found-chapters").querySelectorAll("input:checked")].map((box) => Number(box.value));
  const usual = upload.found.chapters.filter((c) => !c.front_matter).map((c) => c.number);
  $("found-none").hidden = checked.length > 0;
  $("found-next").disabled = !checked.length;
  keepChapters(upload.found.book, checked.join() === usual.join() ? null : checked.join());
}

function setupUpload() {
  for (const name of ["file", "paste", "find"]) $(`source-${name}`).onclick = () => chooseSource(name);
  $("find").addEventListener("submit", (event) => {
    event.preventDefault();
    findBooks();
  });
  $("upload").addEventListener("submit", (event) => {
    event.preventDefault();
    addBook();
  });
  $("found-next").onclick = () => showView("voice", upload.found.book);
}

// Listen: play a book's narrated chapters with the current sentence highlighted.

const LISTEN_POLL_MS = 10000;
const POSITION = "booknar.listen";
const SPEED = "booknar.speed";
const SPEEDS = [0.75, 1, 1.25, 1.5, 2];
const BACK_WITHIN_S = 1;
const FLAG_NOTE = "The highlighted sentence will be recorded again the next time narration runs. "
  + "It plays as it is until then.";
// resume: the saved sentence to open at. heard: this book has been played, so its position is saved.
// loads, opens: the latest audio load and chapter request; an earlier one that finishes later is dropped.
const listen = {
  book: null, contents: null, chapter: null, sentences: [], current: -1, resume: null, heard: false,
  playing: false, loads: 0, opens: 0, drawn: null,
};

function savedPosition() {
  try {
    return JSON.parse(localStorage.getItem(POSITION)) || {};
  } catch (e) {
    return {};
  }
}

function savePosition() {
  const s = listen.sentences[listen.current];
  if (listen.book && s) localStorage.setItem(POSITION, JSON.stringify({ book: listen.book, sentence: s.id }));
}

function clockText(t) {
  if (!isFinite(t)) t = 0;
  const m = Math.floor(t / 60);
  const s = Math.floor(t % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}

function listenMessage(text) {
  setText($("listen-message"), text || "");
  $("listen-message").hidden = !text;
}

// Shows `book`, or with none the last book played.
function enterListen(book) {
  const saved = savedPosition();
  const name = book || saved.book || listen.book;
  if (!name) {
    listenMessage("Nothing has been played yet. Choose Listen on a book in the Library.");
    return;
  }
  if (name === listen.book) refreshListen(true);
  else openBook(name, saved.book === name ? saved.sentence : null);
}

function bookPath(name) {
  return `/api/listen/${encodeURIComponent(name)}`;
}

async function openBook(name, sentenceId) {
  const audio = $("audio");
  Object.assign(listen, {
    book: name, contents: null, chapter: null, sentences: [], current: -1, resume: sentenceId, heard: false,
  });
  listen.opens++;
  listen.loads++;
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
  $("listen-text").replaceChildren();
  listenMessage("");
  showBook();
  sync();
  await refreshListen(true);
}

function playable() {
  return listen.contents ? listen.contents.chapters.filter((c) => c.complete && !c.front_matter) : [];
}

// The header, the chapter list and the chapter buttons; the list is redrawn only when it changes.
function showBook() {
  const contents = listen.contents;
  $("listen-title").textContent = contents ? contents.title : "";
  $("listen-author").textContent = contents && contents.author ? `· ${contents.author}` : "";
  showListenHead();
  $("listen-body").hidden = !contents;
  $("listen-text").hidden = !listen.chapter;
  const at = neighbors();
  $("prev-chapter").disabled = !at.prev;
  $("next-chapter").disabled = !at.next;
  if (!contents) {
    listen.drawn = null;
    return;
  }
  const chapters = contents.chapters.filter((c) => !c.front_matter);
  const current = listen.chapter ? listen.chapter.id : null;
  const key = JSON.stringify([listen.book, current, contents.recording,
    chapters.map((c) => [c.id, c.title, c.complete])]);
  if (key === listen.drawn) return;
  listen.drawn = key;
  $("listen-ready").textContent = `${number(playable().length)} of ${number(chapters.length)} ready`;
  $("listen-chapters").replaceChildren(...chapters.map((c) => {
    const li = el("li");
    const row = c.complete ? button(null, () => openChapter(c.id, null, true), "chapter-row")
      : el("div", null, "chapter-row waiting");
    row.append(el("span", c.number, "chapter-number"), el("span", c.title, "chapter-name"));
    if (!c.complete) {
      const recording = c.id === contents.recording;
      row.append(el("span", recording ? "Recording" : "Not yet", recording ? "note recording" : "note"));
    }
    if (c.id === current) row.setAttribute("aria-current", "true");
    li.append(row);
    return li;
  }));
}

function neighbors() {
  if (!listen.chapter) return {};
  const n = listen.chapter.number;
  return {
    prev: playable().filter((c) => c.number < n).pop(),
    next: playable().find((c) => c.number > n),
  };
}

function audioUrl(chapter) {
  const file = chapter.file.split("/").pop();
  return `${bookPath(listen.book)}/audio/${encodeURIComponent(file)}?v=${encodeURIComponent(chapter.version || "")}`;
}

async function openChapter(id, sentenceId, play) {
  const open = ++listen.opens;
  let chapter;
  try {
    chapter = await api("GET", `${bookPath(listen.book)}/${encodeURIComponent(id)}`);
  } catch (e) {
    notice(e.message);
    return;
  }
  if (open !== listen.opens) return;
  if (!chapter.complete) {
    notice(`${chapter.title} is not narrated and encoded yet.`);
    return;
  }
  listen.chapter = chapter;
  listenMessage("");
  showText(chapter);
  showBook();
  const target = listen.sentences.find((s) => s.id === sentenceId) || listen.sentences[0];
  await loadAudio(chapter, target ? target.start : 0, play);
}

function showText(chapter) {
  const flagged = new Set(chapter.flagged || []);
  const text = $("listen-text");
  listen.sentences = [];
  listen.current = -1;
  const heading = el("h2", chapter.title);
  const paragraphs = chapter.paragraphs.map((p, pi) => {
    const para = el("p");
    p.sentences.forEach((s) => {
      const span = el("span", s.text, "s");
      span.dataset.id = s.id;
      span.title = s.id;
      if (flagged.has(s.id)) span.classList.add("flagged");
      const i = listen.sentences.length;
      span.onclick = () => seekTo(listen.sentences[i].start, true);
      listen.sentences.push({ id: s.id, start: s.start_s, end: s.end_s, paragraph: pi, el: span });
      para.append(span, " ");
    });
    return para;
  });
  text.replaceChildren(heading, ...paragraphs);
}

function loadAudio(chapter, at, play) {
  const audio = $("audio");
  const load = ++listen.loads;
  return new Promise((resolve) => {
    audio.addEventListener("loadedmetadata", () => {
      if (load !== listen.loads) return resolve();
      audio.currentTime = at;
      sync();
      const s = listen.sentences[listen.current];
      if (s) s.el.scrollIntoView({ block: "center" });
      if (play) audio.play().catch(() => {});
      resolve();
    }, { once: true });
    audio.src = audioUrl(chapter);
    audio.load();
  });
}

function seekTo(t, play) {
  const audio = $("audio");
  audio.currentTime = Math.max(0, t);
  sync();
  if (play && audio.paused) audio.play().catch(() => {});
}

function sentenceAt(t) {
  let found = -1;
  for (let i = 0; i < listen.sentences.length; i++) {
    if (listen.sentences[i].start <= t + 0.01) found = i;
    else break;
  }
  return found;
}

function sync() {
  const audio = $("audio");
  const t = audio.currentTime;
  const i = sentenceAt(t);
  if (i !== listen.current) {
    if (listen.sentences[listen.current]) listen.sentences[listen.current].el.classList.remove("current");
    listen.current = i;
    const s = listen.sentences[i];
    if (s) {
      s.el.classList.add("current");
      s.el.scrollIntoView({ block: "nearest", behavior: "smooth" });
      if (listen.heard) savePosition();
    }
  }
  const duration = listen.chapter ? listen.chapter.duration_s : 0;
  const seek = $("seek");
  seek.max = String(duration);
  if (document.activeElement !== seek) seek.value = String(t);
  $("elapsed").textContent = clockText(listen.chapter ? t : 0);
  $("total").textContent = clockText(duration);
  for (const id of ["back-sentence", "play", "forward-sentence", "seek"]) $(id).disabled = !listen.chapter;
  const s = listen.sentences[listen.current];
  const marked = !!s && s.el.classList.contains("flagged");
  $("flag").disabled = !s || marked;
  setText($("flag-text"), marked ? "Sentence marked" : "Sounds wrong?");
  setText($("flag-note"), marked ? FLAG_NOTE : "");
}

// Writes only a change, so a live region is not announced again on every frame.
function setText(node, text) {
  if (node.textContent !== text) node.textContent = text;
}

function tick() {
  sync();
  if (!$("audio").paused) requestAnimationFrame(tick);
}

// To the start of this sentence, or of the previous one from within its first second.
function backSentence() {
  if (!listen.sentences.length) return;
  const t = $("audio").currentTime;
  let i = Math.max(sentenceAt(t), 0);
  if (i > 0 && t - listen.sentences[i].start < BACK_WITHIN_S) i--;
  seekTo(listen.sentences[i].start, false);
}

// To the next sentence; from the last one, to the next chapter.
function forwardSentence() {
  const s = listen.sentences[sentenceAt($("audio").currentTime) + 1];
  if (s) {
    seekTo(s.start, false);
    return;
  }
  const c = neighbors().next;
  if (c) openChapter(c.id, null, !$("audio").paused);
}

function setSpeed(rate) {
  const audio = $("audio");
  // Loading a file sets playbackRate back to defaultPlaybackRate.
  audio.defaultPlaybackRate = rate;
  audio.playbackRate = rate;
  $("speed").textContent = `${rate}× speed`;
}

async function flagCurrent() {
  const s = listen.sentences[listen.current];
  if (!s) return;
  try {
    await api("POST", "/api/flag", { book: listen.book, sentence: s.id });
    s.el.classList.add("flagged");
    notice("");
    sync();
  } catch (e) {
    notice(e.message);
  }
}

async function refreshListen(force) {
  const book = listen.book;
  const open = listen.chapter;
  if (!book || ($("listen").hidden && !force)) return;
  let contents;
  let chapter;
  try {
    [contents, chapter] = await Promise.all([
      api("GET", bookPath(book)),
      open ? api("GET", `${bookPath(book)}/${encodeURIComponent(open.id)}`) : null,
    ]);
  } catch (e) {
    if (book === listen.book && !listen.contents) {
      const missing = e.status === 404 && e.message === `no book ${book}`;
      listenMessage(missing ? `${book} is not in the books folder. Choose Listen on a book in the Library.` : e.message);
    }
    return;
  }
  if (book !== listen.book) return;
  listen.contents = contents;
  showBook();
  if (open !== listen.chapter) return;
  if (!open) {
    const wanted = listen.resume ? listen.resume.split(".")[0] : null;
    const first = playable().find((c) => c.id === wanted) || playable()[0];
    if (first) await openChapter(first.id, first.id === wanted ? listen.resume : null, false);
    else listenMessage("No chapter of this book is ready to listen to yet.");
    return;
  }
  if (!chapter.complete) return;
  const flagged = new Set(chapter.flagged || []);
  if (chapter.version !== listen.chapter.version) {
    const audio = $("audio");
    const playing = listen.playing;
    const at = listen.sentences[listen.current];
    const offset = at ? Math.max(0, audio.currentTime - at.start) : 0;
    const id = at ? at.id : null;
    listen.chapter = chapter;
    showText(chapter);
    const moved = listen.sentences.find((s) => s.id === id);
    await loadAudio(chapter, moved ? Math.min(moved.start + offset, moved.end) : 0, playing);
  } else {
    listen.chapter = chapter;
    for (const s of listen.sentences) s.el.classList.toggle("flagged", flagged.has(s.id));
    sync();
  }
}

function showPlaying(playing) {
  const label = playing ? "Pause" : "Play";
  $("play").setAttribute("aria-label", label);
  $("play").title = label;
  $("play-icon").toggleAttribute("hidden", playing);
  $("pause-icon").toggleAttribute("hidden", !playing);
}

function setupListen() {
  const audio = $("audio");
  const speed = Number(localStorage.getItem(SPEED));
  setSpeed(SPEEDS.includes(speed) ? speed : 1);
  $("speed").onclick = () => {
    const rate = SPEEDS[(SPEEDS.indexOf(audio.playbackRate) + 1) % SPEEDS.length];
    localStorage.setItem(SPEED, String(rate));
    setSpeed(rate);
  };
  $("play").onclick = () => (audio.paused ? audio.play().catch((e) => notice(e.message)) : audio.pause());
  $("back-sentence").onclick = backSentence;
  $("forward-sentence").onclick = forwardSentence;
  $("prev-chapter").onclick = () => { const c = neighbors().prev; if (c) openChapter(c.id, null, !audio.paused); };
  $("next-chapter").onclick = () => { const c = neighbors().next; if (c) openChapter(c.id, null, !audio.paused); };
  $("flag").onclick = flagCurrent;
  $("seek").oninput = () => seekTo(Number($("seek").value), false);
  audio.addEventListener("play", () => {
    listen.playing = true;
    listen.heard = true;
    savePosition();
    showPlaying(true);
    requestAnimationFrame(tick);
  });
  audio.addEventListener("pause", () => {
    if (!audio.error) listen.playing = false;
    showPlaying(false);
    sync();
  });
  // A file encoded again under a playing page fails its next request; reload it at the same sentence.
  audio.addEventListener("error", () => refreshListen(true));
  audio.addEventListener("seeked", sync);
  audio.addEventListener("timeupdate", sync);
  audio.addEventListener("ended", () => { const c = neighbors().next; if (c) openChapter(c.id, null, true); });
  setInterval(refreshListen, LISTEN_POLL_MS);
}

// Voice: pick a mood and traits, make samples that read a line of the book, and narrate with one.

const VOICE_POLL_MS = 5000;
const MOODS = [
  ["Suspenseful", "Low and deliberate, with a hint of unease, like a story told by the fire."],
  ["Warm and cozy", "Warm and friendly, with a smile in the voice."],
  ["Grand", "Rich and resonant, with a sense of occasion."],
  ["Dry and witty", "Dry and precise, with understated humor."],
  ["Gentle", "Soft and soothing, never hurried."],
  ["Bright", "Clear and lively, full of energy."],
];
// Each option: the button's label and its words in the description.
const TRAITS = {
  who: ["Narrator", [["Man", "A middle-aged man"], ["Woman", "A middle-aged woman"], ["Either", "A mature narrator"]]],
  pitch: ["Pitch", [["Deep", "a deep"], ["Middle", "a mid-range"], ["Light", "a light"]]],
  pace: ["Pace", [["Unhurried", "an unhurried"], ["Steady", "a steady"], ["Brisk", "a brisk"]]],
  accent: ["Accent", [["American", " and an American accent"], ["Any", ""]]],
};
const PLAY_PATH = "M8 5v14l11-7z";
const PAUSE_PATH = "M7 5h4v14H7zM13 5h4v14h-4z";
// kept: the seed the user chose to keep, or null. items: seed to that sample's row, updated in place.
// confirm: the change of voice waiting for the user's Switch.
const voice = {
  book: null, view: null, picks: null, lines: null, line: 0, kept: null, items: new Map(), confirm: null,
  reuseDrawn: null, busy: false,
};
const sample = { player: new Audio(), url: null };

function voicePath(name) {
  return `/api/voice/${encodeURIComponent(name)}`;
}

function voiceMessage(text) {
  setText($("voice-message"), text || "");
  $("voice-message").hidden = !text;
}

function describeVoice(picks) {
  const word = (key) => TRAITS[key][1][picks[key]][1];
  return `${word("who")} with ${word("pitch")} voice${word("accent")}, reading at ${word("pace")} pace. `
    + MOODS[picks.mood][1];
}

// A pressed button rewrites the description, replacing any edit.
function pick(key, index) {
  voice.picks[key] = index;
  showPicks();
  $("design-description").value = describeVoice(voice.picks);
}

function showPicks() {
  for (const b of document.querySelectorAll("#design [data-pick]")) {
    b.setAttribute("aria-pressed", String(voice.picks[b.dataset.pick] === Number(b.dataset.index)));
  }
}

function pickButton(key, index, label) {
  const b = button(label, () => pick(key, index));
  b.dataset.pick = key;
  b.dataset.index = index;
  return b;
}

function loadVoice(book) {
  if (!book) {
    showView("library");
    return;
  }
  if (voice.book !== book) {
    Object.assign(voice, {
      book, view: null, picks: { mood: 0, who: 0, pitch: 0, pace: 0, accent: 0 }, lines: null, line: 0,
      kept: null, confirm: null, reuseDrawn: null,
    });
    voice.items = new Map();
    $("candidates").replaceChildren();
    $("voice-title").textContent = "";
    $("design-line").value = "";
    $("design-description").value = describeVoice(voice.picks);
    $("voice-body").hidden = true;
    $("voice-confirm").hidden = true;
    voiceMessage("");
    showPicks();
  }
  refreshVoice(true);
}

async function refreshVoice(force) {
  const book = voice.book;
  if (!book || ($("voice").hidden && !force)) return;
  let view;
  let queue;
  let lines;
  try {
    [view, queue, lines] = await Promise.all([
      api("GET", voicePath(book)),
      api("GET", "/api/queue"),
      voice.lines || api("GET", `${voicePath(book)}/lines`).then((r) => r.lines),
    ]);
  } catch (e) {
    if (book === voice.book) voiceMessage(e.message);
    return;
  }
  if (book !== voice.book) return;
  voiceMessage("");
  const first = !voice.lines;
  voice.view = view;
  voice.lines = lines;
  $("voice-body").hidden = false;
  $("voice-title").textContent = view.title;
  if (first) showLine();
  showCurrent(view);
  showSamples(view);
  showReuse(view);
  showAfter(queue);
}

function showLine() {
  const line = voice.lines[voice.line];
  $("line-found").hidden = !line;
  $("line-typed").hidden = !!line;
  if (!line) return;
  $("line-quote").textContent = `“${line.text}”`;
  $("line-chapter").textContent = `From chapter ${line.chapter}.`;
  $("line-next").hidden = voice.lines.length < 2;
}

function icon(path) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const shape = document.createElementNS(ns, "path");
  shape.setAttribute("d", path);
  svg.append(shape);
  return svg;
}

function playButton(name, url) {
  const b = button(null, () => playSample(url), "sample-play");
  b.dataset.name = name;
  b.dataset.url = url;
  return b;
}

function showPlayButtons() {
  for (const b of document.querySelectorAll(".sample-play")) {
    const playing = sample.url === b.dataset.url && !sample.player.paused;
    if (b.dataset.playing === String(playing)) continue;
    b.dataset.playing = String(playing);
    b.replaceChildren(icon(playing ? PAUSE_PATH : PLAY_PATH));
    b.setAttribute("aria-label", `${playing ? "Pause" : "Play"} ${b.dataset.name}`);
  }
}

// One player for every clip; it loads again after a pause only when another clip was asked for.
function playSample(url) {
  if (sample.url === url && !sample.player.paused) {
    sample.player.pause();
    return;
  }
  if (sample.url !== url || sample.player.ended) {
    sample.url = url;
    sample.player.src = url;
  }
  sample.player.play().catch((e) => notice(e.message));
}

function stopSample() {
  sample.player.pause();
  sample.url = null;
}

function showCurrent(view) {
  const box = $("voice-current");
  const n = view.narrator;
  box.hidden = !n;
  if (!n) return;
  // The version in the URL makes a new narrator a new clip to the player.
  const url = `${voicePath(voice.book)}/narrator.wav?v=${encodeURIComponent(`${n.seed} ${n.description} ${n.ref_text}`)}`;
  if (box.dataset.url !== url) {
    box.dataset.url = url;
    $("current-play").replaceChildren(playButton("the current voice", url));
    $("current-description").textContent = n.description || "";
  }
  $("current-done").textContent = view.done ? `${number(view.done)} sentences narrated with this voice.` : "";
  showPlayButtons();
}

// The sample "Narrate with" would use: the kept one, else the one that is the narrator.
function keptSample() {
  const all = voice.view ? voice.view.candidates : [];
  return all.find((c) => c.seed === voice.kept) || all.find((c) => c.current) || null;
}

// Rows are added newest first and updated in place, so a poll leaves focus and playback alone.
function showSamples(view) {
  const list = $("candidates");
  const seeds = new Set(view.candidates.map((c) => c.seed));
  for (const [seed, item] of voice.items) {
    if (!seeds.has(seed)) {
      item.li.remove();
      voice.items.delete(seed);
    }
  }
  for (const c of view.candidates) {
    if (voice.items.has(c.seed)) continue;
    const li = el("li", null, "sample");
    li.title = c.description;
    const name = el("div", null, "sample-name");
    name.append(el("strong", `Sample ${c.seed}`), el("span", clockText(c.duration_s), "muted"));
    const keep = el("label", null, "keep");
    const radio = el("input");
    radio.type = "radio";
    radio.name = "keep";
    radio.onchange = () => {
      voice.kept = c.seed;
      $("voice-confirm").hidden = true;
      showKept();
    };
    keep.append(radio, "Keep");
    li.append(playButton(`sample ${c.seed}`, `${voicePath(voice.book)}/candidates/${c.seed}.wav`), name, keep);
    const older = [...voice.items.keys()].filter((s) => s < c.seed).sort((a, b) => b - a)[0];
    list.insertBefore(li, older === undefined ? null : voice.items.get(older).li);
    voice.items.set(c.seed, { li, radio });
  }
  const making = view.jobs.length > 0;
  setText($("voice-making"), !making ? ""
    : view.active === null ? "Making samples… Press Resume in the Library to run the job." : "Making samples…");
  $("voice-empty").hidden = making || view.candidates.length > 0;
  setText($("design-make"), view.candidates.length ? "Make three more samples" : "Make three samples");
  showPlayButtons();
  showKept();
}

function showKept() {
  const kept = keptSample();
  for (const [seed, item] of voice.items) {
    const on = !!kept && kept.seed === seed;
    item.radio.checked = on;
    item.li.classList.toggle("kept", on);
  }
  const narrator = voice.view && voice.view.narrator;
  setText($("voice-narrate"), kept ? `Narrate with sample ${kept.seed}`
    : narrator ? "Narrate with the current voice" : "Keep a sample to narrate");
  $("voice-narrate").disabled = voice.busy || !(kept || narrator);
}

function showReuse(view) {
  $("voice-reuse").hidden = !view.reuse.length;
  const key = JSON.stringify([voice.book, view.reuse]);
  if (key === voice.reuseDrawn) return;
  voice.reuseDrawn = key;
  $("reuse-buttons").replaceChildren(...view.reuse.map((other) => {
    const name = `${other.title}’s narrator`;
    const b = button(name, () => reuseVoice(other, name));
    b.disabled = other.current;
    if (other.current) b.title = "This book has this voice";
    return b;
  }));
}

function showAfter(queue) {
  const narration = queue.jobs.filter((j) => j.kind !== "design");
  const mine = narration.findIndex((j) => j.book === voice.book);
  const before = (mine < 0 ? narration : narration.slice(0, mine)).filter((j) => j.book !== voice.book);
  setText($("voice-after"), before.length
    ? `Narration starts after ${before[before.length - 1].title}. You can move it up in the library.` : "");
}

// Runs one change of voice at a time.
async function voiceAction(action) {
  if (voice.busy) return;
  voice.busy = true;
  $("voice-confirm").hidden = true;
  voice.confirm = null;
  showKept();
  try {
    notice("");
    await action();
  } catch (e) {
    notice(e.message);
  }
  voice.busy = false;
  await refreshVoice(false);
  showKept();
}

// Runs `action(confirm)` at once, or after Switch when `count` sentences would be generated again.
function switchVoice(count, name, action) {
  if (!count) {
    voiceAction(() => action(0));
    return;
  }
  voice.confirm = () => voiceAction(() => action(count));
  $("voice-confirm-text").textContent = `${number(count)} sentences narrated with the current voice would be `
    + `generated again with ${name}. Switch?`;
  $("voice-confirm").hidden = false;
  $("voice-switch").focus();
}

async function startNarration(book) {
  const r = await api("POST", "/api/narrate", { book, chapters: pickedChapters(book) });
  if (r.queued) forgetChapters(book);
  showView("library");
}

function narrate() {
  const book = voice.book;
  const c = keptSample();
  if (!c || c.current) {
    voiceAction(() => startNarration(book));
    return;
  }
  switchVoice(c.regenerate, `sample ${c.seed}’s voice`, async (confirm) => {
    await api("POST", "/api/voice/choose", { book, seed: c.seed, confirm });
    await startNarration(book);
  });
}

function reuseVoice(other, name) {
  const book = voice.book;
  switchVoice(other.regenerate, name, async (confirm) => {
    await api("POST", "/api/voice/reuse", { book, from: other.book, confirm });
    voice.kept = null;
    stopSample();
    notice(`${name} reads this book now.`);
  });
}

async function makeSamples() {
  if (!voice.lines) return;
  const line = voice.lines[voice.line];
  const job = {
    book: voice.book,
    description: $("design-description").value.trim(),
    ref_text: line ? line.text : $("design-line").value.trim(),
    language: "English",
    count: 3,
  };
  if (!job.description || !job.ref_text) {
    notice(job.description ? "Type a line for the samples to read." : "Describe the voice first.");
    return;
  }
  $("design-make").disabled = true;
  try {
    await api("POST", "/api/voice/design", job);
    notice("");
  } catch (e) {
    notice(e.message);
  }
  $("design-make").disabled = false;
  await refresh();
  await refreshVoice(true);
}

function setupVoice() {
  $("voice-moods").replaceChildren(...MOODS.map(([label], i) => pickButton("mood", i, label)));
  $("voice-traits").replaceChildren(...Object.entries(TRAITS).map(([key, [label, options]]) => {
    const set = el("fieldset");
    const segments = el("div", null, "segments");
    segments.append(...options.map(([name], i) => pickButton(key, i, name)));
    set.append(el("legend", label), segments);
    return set;
  }));
  $("line-next").onclick = () => {
    voice.line = (voice.line + 1) % voice.lines.length;
    showLine();
  };
  $("design").addEventListener("submit", (event) => {
    event.preventDefault();
    makeSamples();
  });
  $("voice-narrate").onclick = narrate;
  $("voice-switch").onclick = () => { if (voice.confirm) voice.confirm(); };
  $("voice-cancel").onclick = () => { voice.confirm = null; $("voice-confirm").hidden = true; };
  for (const event of ["play", "pause", "ended"]) sample.player.addEventListener(event, showPlayButtons);
  setInterval(refreshVoice, VOICE_POLL_MS);
}
