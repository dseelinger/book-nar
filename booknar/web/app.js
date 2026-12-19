"use strict";

const POLL_MS = 2000;
const $ = (id) => document.getElementById(id);
const VIEWS = ["library", "listen", "voice", "speakers", "add-view"];
let books = [];
// The screen on show; `book` is null on the Library and Add a book.
const shown = { name: "library", book: null, character: null };
// The book the row of page buttons is titled for.
const row = { book: null, title: "", author: "", playOnly: null };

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

// Why the card cannot narrate, or null, as `/api/status` gives it. What needs the card is then hidden.
let noCard = null;
// Why a card that can narrate cannot run Gemma, or null. What needs Gemma is then hidden.
let noGemma = null;

function showCard(s) {
  noCard = (s.narration && s.narration.reason) || null;
  document.body.classList.toggle("no-gpu", !!noCard);
  noGemma = (!noCard && s.gemma && s.gemma.reason) || null;
  document.body.classList.toggle("no-gemma", !!noGemma);
  setText($("speakers-gemma"), noGemma ? `Finding speakers and making voices need Gemma: ${noGemma}.` : "");
  setText($("card-note"), noCard ? `This PC can play books but not narrate them: ${noCard}.` : "");
  $("quit").title = noCard ? "Stop book-nar" : "Pause narration and stop book-nar";
}

function number(n) {
  return n === null || n === undefined ? "–" : Number(n).toLocaleString("en-US");
}

const STATES = {
  idle: "Idle",
  running: "Running",
  waiting: "Waiting for a guarded program to exit",
  copying: "Waiting for a book to be copied",
  pausing: "Pausing: finishing the batch in progress",
  stopping: "Stopping",
  paused: "Paused",
  stopped: "Stopped",
  voiced: "Idle: voices are made, press Resume to narrate",
  failed: "Failed",
};

function showStatus(s) {
  showCard(s);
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
  const voicing = s.job && s.job.kind === "voices";
  $("chapter").textContent = p ? `${p.chapter} ${p.title}`
    : designing && active ? `designing ${s.job.seeds.length} ${s.job.language} voices`
    : voicing && active ? `making voices for ${counted(s.job.characters.length, "character")}`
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

// Whether a job makes voice samples, which it does without waiting for the queue to be started.
function makesSamples(job) {
  return job.kind === "design" || job.kind === "voices";
}

// The job the card is about: the running one, else the failed one, else the first narration job.
function cardJob(s, q) {
  const find = (id) => q.jobs.find((j) => j.id === id);
  return find(q.active) || (s.state === "failed" && s.job && find(s.job.id))
    || q.jobs.find((j) => !makesSamples(j)) || q.jobs[0];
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
  const voices = data.kind === "voices";
  const design = makesSamples(data);
  const speakers = data.kind === "speakers";
  const title = entry ? entry.title : data.title;
  const live = ["running", "waiting", "copying", "pausing", "stopping"].includes(state);
  let line = "Narration is paused";
  if (state === "running") {
    line = voices ? `Making voices for the characters of ${title}`
      : design ? `Making voice samples for ${title}` : speakers ? "Finding who speaks each line" : "Being narrated now";
  }
  else if (state === "waiting") line = `Waiting for ${data.guarded.join(" and ") || "a guarded program"} to close`;
  else if (state === "copying") line = "Waiting for the copy of the book to be finished";
  else if (state === "pausing" || state === "stopping") {
    line = `Pausing after this ${speakers ? "chapter" : voices ? "voice" : "batch"}`;
  }
  else if (state === "voiced") {
    line = `Voices are made for ${title}. Listen to them on Speakers, then press Resume to narrate`;
  }
  else if (state === "failed") line = data.error || "Narration failed";
  $("now-line").textContent = line;
  $("now-line").className = `now-line ${state === "failed" ? "bad" : live ? "warn" : ""}`;
  cover(title, entry ? entry.author : "", $("now-cover"));
  $("now-title").textContent = title;

  const parts = [];
  if (voices) {
    parts.push(live ? "Gemma describes each character’s voice from the book, then three samples are made of each."
      : "The characters’ voices are waiting to be made.");
  } else if (design) {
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
  $("pause").hidden = !(state === "waiting" || state === "copying" || (state === "running" && (!design || data.started)));
  $("stop").hidden = !["running", "waiting", "pausing"].includes(state);
  $("start").hidden = live;
}

// The status and style class of a book this PC cannot narrate, from the manifest's figures.
function listenStatus(b) {
  const { complete, total, duration_s } = b.chapters;
  if (!complete) return ["Not narrated yet", ""];
  if (complete === total) return [`Ready · ${lengthText(duration_s)}`, "good"];
  return [`${number(complete)} of ${number(total)} ready`, ""];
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
  if (b.copying) {
    status = "Being copied";
    kind = "warn";
    if (b.chapters.complete) actions.push(listenButton());
  } else if (b.play_only) {
    [status, kind] = listenStatus(b);
    if (b.chapters.complete) actions.push(listenButton());
  } else if (noCard) {
    [status, kind] = listenStatus(b);
    if (b.chapters.complete) actions.push(listenButton());
    actions.push(voiceButton(b.has_narrator ? "Change voice" : "Choose a voice"));
  } else if (b.finding) {
    status = "Finding speakers";
    kind = "warn";
    if (b.chapters.complete) actions.push(listenButton());
    actions.push(voiceButton(b.has_narrator ? "Change voice" : "Choose a voice"));
  } else if (!b.has_narrator) {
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
  actions.push(button("Speakers", () => showView("speakers", b.book), "link-button"));
  if (!b.active && !b.copying && !b.refused) actions.push(button("Copy", () => askCopy(b), "link-button"));
  if (!b.active && !b.copying && !b.elsewhere) actions.push(button("Delete", () => deleteBook(b), "link-button danger"));
  const art = cover(b.title, b.author, el("div"));
  art.setAttribute("aria-hidden", "true");
  const row = el("div", null, "book-actions");
  row.append(...actions);
  card.append(art, el("h3", b.title), el("p", b.author, "muted"), el("p", status, `status ${kind}`));
  if (b.review) {
    card.append(button(`${counted(b.review, "line")} to review`, () => showView("speakers", b.book),
      "link-button review-count"));
  }
  if (b.play_only) card.append(el("p", b.play_only, "muted play-note"));
  card.append(row);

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

// Asks for the copy's title.
function askCopy(b) {
  $("copy-name").textContent = `Copy “${b.title}”`;
  $("copy-title").value = `${b.title} (copy)`;
  $("copy-form").onsubmit = (event) => {
    event.preventDefault();
    $("copy").close();
    copyBook(b.book, $("copy-title").value);
  };
  $("copy").showModal();
  $("copy-title").select();
}

// The server answers once the copy is whole; meanwhile the book's card says that it is being copied.
function copyBook(book, title) {
  change(() => {
    const copied = api("POST", `/api/books/${encodeURIComponent(book)}/copy`, { title });
    refresh();
    return copied;
  });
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
  if (row.book === book) Object.assign(row, { book: null, title: "", author: "", playOnly: null });
  for (const key of drafts.keys()) if (key.startsWith(`${book}/`)) drafts.delete(key);
  if (voice.book === book) voice.book = null;
  if (speakers.book === book) speakers.book = null;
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
  const key = JSON.stringify([books, q.jobs.map((j) => [j.id, j.book]), noCard]);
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

// The address of a screen. The Library's has no fragment.
function address(name, book, character) {
  if (name === "library") return location.pathname;
  return `#${[name, book, character].filter(Boolean).map(encodeURIComponent).join("/")}`;
}

// Shows a screen and writes its address: a new history entry, unless `replace` or already there.
// `character` is the ID of the character the Voice page is for; without one it is for the narrator.
// Now playing without a book opens the last one played.
function showView(name, book, character, replace) {
  if ((name === "voice" || name === "speakers") && !book) {
    name = "library";
    replace = true;
  }
  if (name === "listen") book = book || savedPosition().book || listen.book;
  if (name === "library" || name === "add-view") book = null;
  if (name !== "voice") character = null;
  const url = address(name, book, character);
  const push = !replace && new URL(url, location.href).href !== location.href;
  history[push ? "pushState" : "replaceState"](null, "", url);

  Object.assign(shown, { name, book: book || null, character: character || null });
  if (shown.book && shown.book !== row.book) {
    Object.assign(row, { book: shown.book, title: "", author: "", playOnly: null });
  }
  for (const tab of document.querySelectorAll(".tab")) {
    tab.setAttribute("aria-pressed", String(tab.dataset.view === name));
  }
  for (const view of document.querySelectorAll(".view")) view.hidden = view.id !== name;
  showBookRow();
  stopSample();
  window.scrollTo(0, 0);
  if (name === "library") refresh();
  if (name === "add-view") loadBooks();
  if (name === "listen") enterListen(shown.book);
  if (name === "voice") loadVoice(shown.book, shown.character);
  if (name === "speakers") loadSpeakers(shown.book);
}

// Shows the screen the address names, in the current history entry.
function showAddress() {
  let parts;
  try {
    parts = location.hash.slice(1).split("/").map(decodeURIComponent);
  } catch (e) {
    parts = [];
  }
  const [name, book, character] = parts;
  showView(VIEWS.includes(name) ? name : "library", book, character, true);
}

function openListen(book) {
  showView("listen", book);
}

// The pinned row of the shown book's pages, with why this PC can only play the book; the controls that
// would change it are then hidden. A character's voice is marked as part of Speakers.
function showBookRow() {
  const playOnly = (shown.book && row.playOnly) || "";
  $("book-row").hidden = !shown.book;
  document.body.classList.toggle("play-only", !!playOnly);
  setText($("row-note"), playOnly);
  $("row-note").hidden = !playOnly;
  setText($("row-title"), row.title);
  setText($("row-author"), row.author ? `· ${row.author}` : "");
  const current = shown.character ? "speakers" : shown.name;
  for (const b of document.querySelectorAll("#book-row [data-page]")) {
    if (b.dataset.page !== current) b.removeAttribute("aria-current");
    else b.setAttribute("aria-current", shown.character ? "true" : "page");
  }
}

// Fills the row from a page's data. Data for a book other than the one on show is ignored.
function nameBook(book, { title, author, play_only: playOnly }) {
  if (book !== shown.book) return;
  Object.assign(row, { book, title, author, playOnly });
  showBookRow();
}

document.addEventListener("DOMContentLoaded", () => {
  const top = $("top");
  new ResizeObserver(() => document.documentElement.style.setProperty("--top", `${top.offsetHeight}px`))
    .observe(top);
  history.scrollRestoration = "manual";
  for (const tab of document.querySelectorAll(".tab")) {
    // Now playing, pressed while open, keeps its book.
    tab.onclick = () => showView(tab.dataset.view,
      tab.dataset.view === "listen" && shown.name === "listen" ? shown.book : null);
  }
  for (const b of document.querySelectorAll("#book-row [data-page]")) {
    b.onclick = () => showView(b.dataset.page, shown.book);
  }
  $("start").onclick = () => change(() => api("POST", "/api/start"));
  $("pause").onclick = () => change(() => api("POST", "/api/pause"));
  $("stop").onclick = () => change(() => api("POST", "/api/stop"));
  $("quit").onclick = quit;
  $("copy-cancel").onclick = () => $("copy").close();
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
  setupSpeakers();
  window.addEventListener("popstate", showAddress);
  api("GET", "/api/status").then(showCard).catch(() => {}).then(showAddress);
  setInterval(refresh, POLL_MS);
});

// Add a book: upload a file or pasted text, then choose its chapters.

const MAX_UPLOAD = { txt: 16, epub: 50, docx: 50 }; // MB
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
  if (!paste && /\.doc$/i.test(file.name)) {
    uploadMessage("A .doc file cannot be read. Save it as .docx in Word.");
    return;
  }
  if (!paste && !/\.(txt|epub|docx)$/i.test(file.name)) {
    uploadMessage("A book is added from a .txt, .epub or .docx file.");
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
const MIN_LINES = "booknar.minLines";
const DEFAULT_MIN_LINES = 12;
const SPEEDS = [0.75, 1, 1.25, 1.5, 2];
const BACK_WITHIN_S = 1;
const FLAG_NOTE = "The highlighted sentence will be recorded again the next time narration runs. "
  + "It plays as it is until then.";
// resume: the saved sentence to open at.
// heard: this book has been played or a sentence of it clicked, so its position is saved.
// loads, opens: the latest audio load and chapter request; an earlier one that finishes later is dropped.
const listen = {
  book: null, contents: null, chapter: null, sentences: [], current: -1, resume: null, heard: false,
  playing: false, loads: 0, opens: 0, drawn: null,
  // fixing: the sentence whose speaker is being changed. lines: what the speaker list was drawn from.
  fixing: null, lines: "",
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
  if (name === listen.book) {
    showBook();
    refreshListen(true);
  } else {
    openBook(name, saved.book === name ? saved.sentence : null);
  }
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
  listen.fixing = null;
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
  if (contents) nameBook(listen.book, contents);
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
    const row = c.complete ? button(null, () => openChapter(c.id, null, !$("audio").paused), "chapter-row")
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

async function downloadMp3() {
  const chapter = listen.chapter;
  if (!chapter || !chapter.complete || listen.downloading) return;
  listen.downloading = true;
  sync();
  notice("");
  setText($("flag-note"), "Making the MP3…");
  try {
    const r = await fetch(`${bookPath(listen.book)}/mp3/${String(chapter.number).padStart(3, "0")}.mp3`);
    if (!r.ok) await answer(r);
    const link = el("a");
    link.href = URL.createObjectURL(await r.blob());
    link.download = /filename="([^"]*)"/.exec(r.headers.get("Content-Disposition"))[1];
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
  } catch (e) {
    notice(e.message);
  } finally {
    listen.downloading = false;
    sync();
  }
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
  listen.fixing = null;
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
      span.onclick = () => clickSentence(i);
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

function seekTo(t) {
  $("audio").currentTime = Math.max(0, t);
  sync();
}

// Goes to a clicked sentence without starting the player, and keeps it as the reader's place.
function clickSentence(i) {
  const s = listen.sentences[i];
  if (listen.fixing !== s.id) listen.fixing = null;
  listen.heard = true;
  seekTo(s.start);
  savePosition();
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
  const c = listen.chapter;
  $("download-mp3").disabled = !c || !c.complete || !!listen.downloading;
  setText($("download-mp3"), listen.downloading ? "Making the MP3…" : "Download MP3");
  setText($("flag-note"), listen.downloading ? "Making the MP3…" : marked && !noCard ? FLAG_NOTE : "");
  showLineSpeakers();
}

// Who speaks each quotation of the current sentence, or of the one being fixed; redrawn only when
// that changes, so an open choice is left alone.
function showLineSpeakers() {
  const data = listen.chapter && listen.chapter.speakers;
  const current = listen.sentences[listen.current];
  const id = listen.fixing || (current && current.id);
  const lines = (data && data.sentences[id]) || [];
  const key = JSON.stringify([id, lines, listen.fixing, data && data.characters]);
  if (key === listen.lines) return;
  listen.lines = key;
  const list = $("line-speakers");
  list.hidden = !lines.length;
  list.replaceChildren(...lines.map((line) => lineSpeaker(data, id, line)));
}

function lineSpeaker(data, sentenceId, line) {
  const li = el("li");
  const who = line.character === NARRATOR ? "The narrator" : line.name || "No speaker named";
  li.append(el("strong", who), el("span", line.text, "said"));
  if (!listen.fixing) {
    li.append(button("Wrong speaker", () => { listen.fixing = sentenceId; showLineSpeakers(); }));
    return li;
  }
  const select = el("select");
  select.setAttribute("aria-label", `Who speaks ${line.id}`);
  select.append(...[["", "Choose a speaker…"], [NARRATOR, "The narrator"],
    ...data.characters.map((c) => [c.id, c.name])]
    .filter(([value]) => value !== line.character).map(([value, text]) => option(value, text)));
  li.append(select, button("Assign", () => {
    if (select.value) reassign(line.id, select.value);
    else notice("Choose who speaks the line first.");
  }), button("Cancel", () => { listen.fixing = null; showLineSpeakers(); }));
  return li;
}

async function reassign(quotation, character) {
  try {
    notice("");
    await api("POST", `${speakersPath(listen.book)}/reassign`, { quotation, character });
  } catch (e) {
    notice(e.message);
    return;
  }
  listen.fixing = null;
  await refreshListen(true);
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
  seekTo(listen.sentences[i].start);
}

// To the next sentence; from the last one, to the next chapter.
function forwardSentence() {
  const s = listen.sentences[sentenceAt($("audio").currentTime) + 1];
  if (s) {
    seekTo(s.start);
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
  $("download-mp3").onclick = downloadMp3;
  $("seek").oninput = () => seekTo(Number($("seek").value));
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

// Voice: describe the voice or leave it to Gemma, make samples that read a line of the book, and narrate with one.

const VOICE_POLL_MS = 5000;
const PLAY_PATH = "M8 5v14l11-7z";
const PAUSE_PATH = "M7 5h4v14H7zM13 5h4v14h-4z";
// character: the character ID the page chooses a voice for, or null for the narrator.
// kept: the seed the user chose to keep, or null. items: seed to that sample's row, updated in place.
// confirm: the change of voice waiting for the user's Switch.
const voice = {
  book: null, character: null, view: null, lines: null, line: 0, kept: null,
  items: new Map(),
  confirm: null, reuseDrawn: null, voicesDrawn: null, busy: false,
};
const sample = { player: new Audio(), url: null };
// What the user last typed in each voice page's text box, by `draftKey`.
const drafts = new Map();

function draftKey(book, character) {
  return `${book}/${character || ""}`;
}

function keepDraft() {
  drafts.set(draftKey(voice.book, voice.character), $("design-description").value);
  showDescriptionNote();
}

function voicePath(name) {
  return `/api/voice/${encodeURIComponent(name)}`;
}

function voiceMessage(text) {
  setText($("voice-message"), text || "");
  $("voice-message").hidden = !text;
}

// Says what the text box does when it is empty: Gemma writes the description from the book.
function showDescriptionNote() {
  const empty = !$("design-description").value.trim();
  $("design-gemma").hidden = !empty;
  $("design-typed").hidden = empty;
  setText($("design-time"), empty ? "Takes a few minutes: Gemma reads the book first." : "Takes about a minute.");
  // Without Gemma an empty box makes nothing, and the page asks for a description instead.
  $("design-make").hidden = !!noGemma && empty;
  $("design-time").hidden = !!noGemma && empty;
  setText($("design-needed"), noGemma && empty ? `Type a description of the voice. ${noGemma}.` : "");
}

// Puts Gemma's description of the voice in the text box until the user types there.
function showDescription(view) {
  if (view.description && !drafts.has(draftKey(voice.book, voice.character))
      && $("design-description").value !== view.description) {
    $("design-description").value = view.description;
  }
  showDescriptionNote();
}

function loadVoice(book, character) {
  if (voice.book !== book || voice.character !== character) {
    // A box the user emptied opens with Gemma's description.
    if (drafts.get(draftKey(book, character)) === "") drafts.delete(draftKey(book, character));
    const draft = drafts.get(draftKey(book, character));
    Object.assign(voice, {
      book, character, view: null, lines: null,
      line: 0, kept: null, confirm: null, reuseDrawn: null, voicesDrawn: null,
    });
    voice.items = new Map();
    $("candidates").replaceChildren();
    $("voice-title").textContent = "";
    $("voice-ask").textContent = "";
    $("voice-ask-end").textContent = "";
    $("character-voices").hidden = true;
    $("voice-from").hidden = true;
    $("voice-from-paragraph-label").hidden = true;
    $("voice-from-chapter").replaceChildren();
    $("voice-back").hidden = !character;
    $("voice-after").hidden = !!character;
    $("design-line").value = "";
    $("recording").reset();
    if (capture.state !== "recording") setText($("capture-status"), "");
    $("design-description").value = draft || "";
    $("voice-body").hidden = true;
    $("voice-confirm").hidden = true;
    voiceMessage("");
    showDescriptionNote();
  }
  refreshVoice(true);
  refreshCapture();
}

async function refreshVoice(force) {
  const book = voice.book;
  const character = voice.character;
  if (!book || ($("voice").hidden && !force)) return;
  const stale = () => book !== voice.book || character !== voice.character;
  let view;
  let queue;
  let lines;
  try {
    [view, queue, lines] = await Promise.all([
      api("GET", character ? `${voicePath(book)}?character=${encodeURIComponent(character)}` : voicePath(book)),
      api("GET", "/api/queue"),
      voice.lines || api("GET", `${voicePath(book)}/lines`).then((r) => r.lines),
    ]);
  } catch (e) {
    if (!stale()) voiceMessage(e.message);
    return;
  }
  if (stale()) return;
  voiceMessage("");
  const first = !voice.lines;
  voice.view = view;
  voice.lines = lines;
  nameBook(book, view);
  $("voice-body").hidden = false;
  const ask = character ? "Who should speak for" : "Who should read";
  setText($("voice-ask"), view.play_only ? (character ? "The voices of" : "The voice that reads") : ask);
  setText($("voice-ask-end"), view.play_only ? "" : "?");
  $("voice-title").textContent = character ? view.character.name : view.title;
  if (first) showLine();
  if (character) offerSampleLine(view);
  showCurrent(view);
  if (character) showCharacterVoices(view);
  showDescription(view);
  showSamples(view);
  showReuse(view);
  if (!character) showAfter(queue);
}

function voiceFrom(v) {
  return v.from === null ? "from the start of the book" : `from paragraph ${v.from}`;
}

// The voices the character has, and where in the book a new one starts.
function showCharacterVoices(view) {
  const voices = view.character.voices;
  const key = JSON.stringify(voices);
  if (key !== voice.voicesDrawn) {
    voice.voicesDrawn = key;
    $("character-voices").replaceChildren(...voices.map((v) => {
      const li = el("li", null, "sample");
      const name = el("div", null, "sample-name");
      name.append(el("strong", `Voice ${voiceFrom(v)}`), el("span", v.description || "", "muted"));
      li.append(playButton(`the voice ${voiceFrom(v)}`, `${voicePath(voice.book)}/voices/${v.voice}.wav`), name);
      return li;
    }));
  }
  $("character-voices").hidden = !voices.length;
  $("voice-from").hidden = !voices.length;
  if (voices.length && !$("voice-from-chapter").options.length) loadFromChapters();
  showPlayButtons();
}

function option(value, text) {
  const o = el("option", text);
  o.value = value;
  return o;
}

async function loadFromChapters() {
  const select = $("voice-from-chapter");
  const book = voice.book;
  select.replaceChildren(option("", "the start of the book"));
  try {
    const contents = await api("GET", bookPath(book));
    if (book !== voice.book) return;
    select.replaceChildren(option("", "the start of the book"), ...contents.chapters.map((c) => option(c.id, c.title)));
  } catch (e) {
    notice(e.message);
  }
}

async function loadFromParagraphs() {
  const chapter = $("voice-from-chapter").value;
  const book = voice.book;
  $("voice-from-paragraph-label").hidden = !chapter;
  $("voice-from-paragraph").replaceChildren();
  $("voice-confirm").hidden = true;
  if (!chapter) return;
  try {
    const { paragraphs } = await api("GET", `${speakersPath(book)}/chapters/${chapter}`);
    if (book !== voice.book || chapter !== $("voice-from-chapter").value) return;
    $("voice-from-paragraph").replaceChildren(...paragraphs.map(paragraphOption));
  } catch (e) {
    notice(e.message);
  }
}

function paragraphOption(p) {
  const text = p.text.length > 70 ? `${p.text.slice(0, 70)}…` : p.text;
  return option(p.id, `${p.id}: ${text}`);
}

// The paragraph a new voice starts at, or null for the start of the book; undefined while it loads.
function voiceStart() {
  if (!voice.view.character.voices.length || !$("voice-from-chapter").value) return null;
  return $("voice-from-paragraph").value || undefined;
}

// Puts the line the character's samples read first, unless the user has picked or typed another.
function offerSampleLine(view) {
  const own = view.sample_line;
  if (!own || voice.line || $("design-line").value || (voice.lines[0] && voice.lines[0].text === own)) return;
  const found = voice.lines.find((l) => l.text === own);
  voice.lines = [found || { text: own, chapter: null }, ...voice.lines.filter((l) => l !== found)];
  showLine();
}

function showLine() {
  const line = voice.lines[voice.line];
  $("line-found").hidden = !line;
  $("line-typed").hidden = !!line;
  if (!line) return;
  $("line-quote").textContent = `“${line.text}”`;
  $("line-chapter").textContent = line.chapter === null ? "The line the first samples read."
    : `From chapter ${line.chapter}.`;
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
    b.disabled = capture.state === "recording";
    const playing = sample.url === b.dataset.url && !sample.player.paused;
    if (b.dataset.playing === String(playing)) continue;
    b.dataset.playing = String(playing);
    b.replaceChildren(icon(playing ? PAUSE_PATH : PLAY_PATH));
    b.setAttribute("aria-label", `${playing ? "Pause" : "Play"} ${b.dataset.name}`);
  }
}

// One player for every clip; it loads again after a pause only when another clip was asked for.
function playSample(url) {
  if (capture.state === "recording") return;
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

// The sample "Narrate with" would use: the kept one, else the one that is the narrator. For a
// character it is the kept one, else the one the server preselects.
function keptSample() {
  const all = voice.view ? voice.view.candidates : [];
  return all.find((c) => c.seed === voice.kept)
    || all.find((c) => (voice.character ? c.seed === voice.view.preselected : c.current)) || null;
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
    if (c.file) name.append(el("span", `${c.file} at ${startText(c.start_s)}`, "muted"));
    else if (!c.model) name.append(el("span", c.description, "muted"));
    const keep = el("label", null, "keep changes");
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
  if (noCard && !voice.character) {
    // Keeping is all the button does here, so the voice the book has is not offered.
    const other = !!kept && !kept.current;
    setText($("voice-narrate"), other ? `Keep sample ${kept.seed} as the voice`
      : kept ? `Sample ${kept.seed} is the book’s voice` : "Keep a sample for the book");
    $("voice-narrate").disabled = voice.busy || !other;
    return;
  }
  let label = kept ? `Narrate with sample ${kept.seed}`
    : narrator ? "Narrate with the current voice" : "Keep a sample to narrate";
  if (voice.character) {
    const name = voice.view ? voice.view.character.name : "the character";
    label = kept ? `Use sample ${kept.seed} for ${name}` : `Keep a sample for ${name}`;
  }
  setText($("voice-narrate"), label);
  $("voice-narrate").disabled = voice.busy || !(kept || narrator);
}

function showReuse(view) {
  $("voice-reuse").hidden = !view.reuse.length;
  const key = JSON.stringify([voice.book, view.reuse]);
  if (key === voice.reuseDrawn) return;
  voice.reuseDrawn = key;
  $("reuse-buttons").replaceChildren(...view.reuse.map((other) => {
    const name = other.character ? `${other.character} in ${other.title}` : `${other.title}’s narrator`;
    const b = button(name, () => (voice.character ? giveVoice({ book: other.book, voice: other.voice }, name)
      : reuseVoice(other, name)));
    b.disabled = other.current;
    if (other.current) b.title = voice.character ? "The character has this voice" : "This book has this voice";
    if (!voice.character) return b;
    const clip = other.voice === "narrator" ? "narrator.wav" : `voices/${other.voice}.wav`;
    const pair = el("span", null, "reuse-pair");
    pair.append(playButton(name, `${voicePath(other.book)}/${clip}`), b);
    return pair;
  }));
  showPlayButtons();
}

function showAfter(queue) {
  const narration = queue.jobs.filter((j) => !makesSamples(j));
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

// Asks for Switch, then runs `action`.
function askSwitch(text, action) {
  voice.confirm = () => voiceAction(action);
  $("voice-confirm-text").textContent = text;
  $("voice-confirm").hidden = false;
  $("voice-switch").focus();
}

// Runs `action(confirm)` at once, or after Switch when `count` sentences would be generated again.
function switchVoice(count, name, action) {
  if (!count) {
    voiceAction(() => action(0));
    return;
  }
  askSwitch(`${number(count)} sentences narrated with the current voice would be generated again with ${name}. Switch?`,
    () => action(count));
}

// Gives the character the voice `source` names, a candidate `seed` or another book's `voice`, after
// saying how many parts would be generated again.
async function giveVoice(source, name) {
  const start = voiceStart();
  if (start === undefined) {
    notice("Wait for the paragraphs to load.");
    return;
  }
  const book = voice.book;
  const job = { ...source, character: voice.character, from: start };
  const path = `${speakersPath(book)}/voice`;
  const who = voice.view.character.name;
  const give = async (confirm) => {
    await api("POST", path, { ...job, confirm });
    voice.kept = null;
    stopSample();
    notice(confirm ? `${who} has that voice. To be recorded again the next time the book is narrated: `
      + `${counted(confirm, "part")}.` : `${who} has that voice.`);
  };
  await voiceAction(async () => {
    const { regenerate } = await api("POST", path, { ...job, preview: true });
    // The page may by now be for another book or character.
    if (voice.book !== book || voice.character !== job.character) return;
    if (!regenerate) await give(0);
    else {
      askSwitch(`${counted(regenerate, "narrated part")} would be generated again with ${name}. Switch?`,
        () => give(regenerate));
    }
  });
}

async function startNarration(book) {
  const r = await api("POST", "/api/narrate", { book, chapters: pickedChapters(book) });
  if (r.queued) forgetChapters(book);
  showView("library");
}

function narrate() {
  const book = voice.book;
  const c = keptSample();
  if (voice.character) {
    if (c) giveVoice({ seed: c.seed }, `sample ${c.seed}’s voice`);
    return;
  }
  if (noCard) {
    if (!c || c.current) return;
    switchVoice(c.regenerate, `sample ${c.seed}’s voice`, async (confirm) => {
      await api("POST", "/api/voice/choose", { book, seed: c.seed, confirm });
      notice(`Sample ${c.seed} is the book’s voice now.`);
    });
    return;
  }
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
    character: voice.character,
  };
  if (!job.ref_text) {
    notice("Type a line for the samples to read.");
    return;
  }
  if (!job.description && noGemma) return;
  // Gemma's description shows in the box once it is written.
  if (!job.description) drafts.delete(draftKey(voice.book, voice.character));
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

// Seconds from "1:23", "1:02:03" or "83"; NaN for anything else. Minutes and seconds after the first
// part are below 60, and only the last part has a fraction.
function parseClock(text) {
  const parts = text.trim().split(":");
  if (parts.length > 3) return NaN;
  const ok = parts.every((p, i) => (i === parts.length - 1 ? /^\d+(\.\d+)?$/ : /^\d+$/).test(p)
    && (i === 0 || Number(p) < 60));
  return ok ? parts.reduce((total, p) => total * 60 + Number(p), 0) : NaN;
}

// "m:ss", or "h:mm:ss" from an hour, as the server names a sample's start time.
function startText(t) {
  const whole = Math.floor(t);
  const h = Math.floor(whole / 3600);
  const m = Math.floor((whole % 3600) / 60);
  const s = String(whole % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
}

// Sends the chosen sound file with the start time. The file stays chosen, so a later time can be tried.
async function makeRecordingSample() {
  const file = $("recording-file").files[0];
  const start = parseClock($("recording-start").value);
  if (!file) {
    notice("Choose a sound file.");
    return;
  }
  if (!isFinite(start)) {
    notice("Give the start time as minutes and seconds, such as 1:23.");
    return;
  }
  const query = new URLSearchParams({ book: voice.book, name: file.name, start: String(start) });
  if (voice.character) query.set("character", voice.character);
  const make = $("recording-make");
  make.disabled = true;
  setText(make, "Making…");
  try {
    await answer(await fetch(`/api/voice/sample?${query}`, {
      method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file,
    }));
    notice("");
  } catch (e) {
    notice(e.message);
  }
  make.disabled = false;
  setText(make, "Make a sample");
  await refreshVoice(true);
}

// Recording what Windows plays, offered only on the PC that runs book-nar. state: the recording's
// state as last seen; watched: this page saw it recording, so its end is reported here.
const CAPTURE_POLL_MS = 500;
const capture = { state: null, watched: false, timer: null };

async function refreshCapture() {
  clearTimeout(capture.timer);
  let s;
  try {
    s = await api("GET", "/api/record");
  } catch (e) {
    if (capture.state === "recording") capture.timer = setTimeout(refreshCapture, CAPTURE_POLL_MS);
    return;
  }
  $("capture").hidden = !s.available;
  const recording = s.available && s.state === "recording";
  capture.state = s.available ? s.state : null;
  setText($("capture-button"), recording ? "Cancel" : "Record");
  if (recording) {
    capture.watched = true;
    const seconds = Number(s.speech_s || 0).toFixed(1);
    setText($("capture-status"), `Recording ${s.device || "the output device"}: ${seconds} s of speech so far.`);
    capture.timer = setTimeout(refreshCapture, CAPTURE_POLL_MS);
  } else if (capture.watched) {
    capture.watched = false;
    const ended = {
      done: `Recorded sample ${s.seed}.`,
      cancelled: "Recording cancelled; no sample was made.",
      failed: `The recording made no sample: ${s.message}.`,
    };
    setText($("capture-status"), ended[s.state] || "");
    refreshVoice(true);
  }
  showPlayButtons();
}

async function pressCapture() {
  const button = $("capture-button");
  button.disabled = true;
  try {
    if (capture.state === "recording") {
      await api("POST", "/api/record/cancel");
    } else {
      stopSample();
      setText($("capture-status"), "");
      await api("POST", "/api/record", { book: voice.book, character: voice.character });
    }
  } catch (e) {
    setText($("capture-status"), e.message);
  }
  button.disabled = false;
  await refreshCapture();
}

function setupVoice() {
  $("line-next").onclick = () => {
    voice.line = (voice.line + 1) % voice.lines.length;
    showLine();
  };
  $("design-description").oninput = keepDraft;
  $("design").addEventListener("submit", (event) => {
    event.preventDefault();
    makeSamples();
  });
  $("recording").addEventListener("submit", (event) => {
    event.preventDefault();
    makeRecordingSample();
  });
  $("capture-button").onclick = pressCapture;
  $("voice-narrate").onclick = narrate;
  $("voice-switch").onclick = () => { if (voice.confirm) voice.confirm(); };
  $("voice-cancel").onclick = () => { voice.confirm = null; $("voice-confirm").hidden = true; };
  $("voice-back").onclick = () => showView("speakers", voice.book);
  $("voice-from-chapter").onchange = loadFromParagraphs;
  $("voice-from-paragraph").onchange = () => { $("voice-confirm").hidden = true; };
  for (const event of ["play", "pause", "ended"]) sample.player.addEventListener(event, showPlayButtons);
  setInterval(refreshVoice, VOICE_POLL_MS);
}

// Speakers: who speaks each line of a book, its cast, its narrators and the lines to review.

const SPEAKERS_POLL_MS = 3000;
const NARRATOR = "narrator"; // the book's narrator, where a character ID is expected
// chosen: a select's key to the value picked in it, kept across redraws. open: the chapters whose
// narrators are shown. paragraphs: chapter ID to its paragraphs, once read.
const speakers = {
  book: null, view: null, drawn: null, chosen: {}, open: new Set(), namesOpen: new Set(), paragraphs: new Map(), busy: false,
};

function speakersPath(name) {
  return `/api/speakers/${encodeURIComponent(name)}`;
}

function counted(n, thing) {
  return `${number(n)} ${thing}${n === 1 ? "" : "s"}`;
}

function speakersMessage(text) {
  setText($("speakers-message"), text || "");
  $("speakers-message").hidden = !text;
}

function loadSpeakers(book) {
  if (speakers.book !== book) {
    Object.assign(speakers, { book, view: null, drawn: null, chosen: {}, open: new Set(), namesOpen: new Set(), paragraphs: new Map() });
    $("speakers-body").hidden = true;
    $("speakers-title").textContent = "";
    $("speakers-again").hidden = true;
  }
  speakersMessage("");
  refreshSpeakers();
}

function findingSpeakers(view) {
  return !!view && (view.jobs.length > 0 || view.making.length > 0 || view.awaiting
    || !!(view.setup && view.setup.running));
}

async function refreshSpeakers() {
  const book = speakers.book;
  if (!book) return;
  let view;
  let review;
  try {
    [view, review] = await Promise.all([
      api("GET", speakersPath(book)),
      api("GET", `${speakersPath(book)}/review`),
    ]);
  } catch (e) {
    if (book === speakers.book) speakersMessage(e.message);
    return;
  }
  if (book !== speakers.book) return;
  speakers.view = view;
  nameBook(book, view);
  speakersMessage("");
  $("speakers-body").hidden = false;
  $("speakers-title").textContent = view.title;
  showFinding(view);
  showMaking(view);
  const key = JSON.stringify([view.cast, view.chapters, view.making, view.groups, view.play_only, review]);
  if (key === speakers.drawn) return;
  speakers.drawn = key;
  showGroups(view);
  showCast(view);
  showNarrators(view);
  showReview(view, review);
  showPlayButtons();
}

function showFinding(view) {
  const setup = view.setup;
  const downloading = !!setup && setup.running;
  const failed = !noGemma && !!setup && !downloading && setup.state === "failed" && setup.needed;
  const job = view.jobs[0];
  const left = counted(view.waiting, "chapter");
  let state = "Speakers are found for every chapter.";
  if (noCard || noGemma || view.play_only) {
    state = !view.on ? "Speakers are off: the narrator reads every line."
      : view.waiting ? `Speakers are not found for ${left}.` : state;
    if (noGemma && !view.play_only && view.on && view.waiting) state += " A chapter waiting for them is not narrated until you turn off speakers.";
  } else if (downloading) {
    state = view.awaiting ? "Downloading the speaker model. Speakers are found when it finishes."
      : "Setting up the speaker model.";
  } else if (failed) {
    state = "Setting up the speaker model failed. The log says why; fix that, then press Find speakers.";
  } else if (!view.on) {
    state = "Speakers are off: the narrator reads every line.";
  } else if (job && view.active === job.id) {
    state = view.waiting ? `Finding who speaks each line: ${left} to go.` : "Grouping the names that mean one speaker.";
  } else if (job) {
    state = view.queue_running ? "Finding speakers is waiting for its turn in the queue."
      : "Finding speakers is in the queue, which is paused. Its jobs run in order.";
  } else if (view.waiting) {
    state = `Speakers are not found yet for ${left}.`;
  } else if (view.group_wanted) {
    state = "Speakers are found for every chapter. Their names are not grouped yet: press Group names.";
  }
  setText($("speakers-state"), state);
  $("speakers-state").className = `state ${failed && !noCard ? "bad" : ""}`;
  const log = $("speakers-log");
  const lines = !noCard && (downloading || failed) && setup.log ? setup.log : [];
  const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 4;
  setText(log, lines.join("\n"));
  log.hidden = !lines.length;
  if (atEnd) log.scrollTop = log.scrollHeight;
  // With speakers off, a job left in the queue does nothing, so they can still be turned on.
  $("speakers-find").hidden = downloading || (view.on && (!!job || (!view.waiting && !view.group_wanted)));
  setText($("speakers-find"), view.on && !view.waiting && view.group_wanted ? "Group names" : "Find speakers");
  $("speakers-stop").hidden = !downloading;
  $("speakers-run").hidden = !view.on || !job || view.queue_running;
  $("speakers-off").hidden = !view.on;
}

// The fewest lines a speaker needs to be listed on the Cast.
function minLines() {
  const stored = localStorage.getItem(MIN_LINES);
  const n = stored === null ? NaN : Number(stored);
  return Number.isInteger(n) && n >= 0 ? n : DEFAULT_MIN_LINES;
}

// Whether the row's speaker tells part of a chapter, which its line count does not show.
function narrates(view, row) {
  const key = row.id ? null : nameKey(row.name);
  return view.chapters.some((c) => c.marks.some((m) => row.id && m.character === row.id)
    || c.stretches.some((s) => s.told && (row.id ? s.character === row.id : !s.character && s.name && nameKey(s.name) === key)));
}

// A group's lines added together: its main name's and those of the names it asks about.
function groupLines(group) {
  return group.names.reduce((n, name) => n + name.lines, group.lines);
}

// The groups that the number box leaves showing; none for a book this PC can only play.
function shownGroups(view) {
  if (view.play_only) return [];
  const least = minLines();
  return view.groups.filter((g) => groupLines(g) >= least);
}

// The keys of the names that the groups ask about.
function waitingKeys(groups) {
  return new Set(groups.flatMap((g) => g.names.map((n) => nameKey(n.name))));
}

// A row's lines, with those of the names its shown group asks about.
function rowLines(view, row) {
  const group = shownGroups(view).find((g) => (row.id ? g.character === row.id
    : !g.character && nameKey(g.main) === nameKey(row.name)));
  return group ? groupLines(group) : row.lines;
}

// The cast rows that the number box leaves showing, less the names a shown group asks about.
function shownCast(view) {
  const least = minLines();
  const waiting = waitingKeys(shownGroups(view));
  return view.cast.filter((row) => (row.id || !waiting.has(nameKey(row.name)))
    && (rowLines(view, row) >= least || narrates(view, row)));
}

// The characters with neither a voice nor samples that no job makes samples for, among those shown.
function lackingVoices(view) {
  const shown = new Set(shownCast(view));
  return characters(view).filter((c) => shown.has(c) && !c.voices.length && !c.samples && !view.making.includes(c.id));
}

// The names shown that Make voices makes characters of: not labels, and not asked about by a group.
function namesToCast(view) {
  const waiting = waitingKeys(view.groups);
  return shownCast(view).filter((row) => !row.id && /\p{Lu}/u.test(row.name) && !waiting.has(nameKey(row.name)));
}

// Their Voice pages open with Gemma's description, not with a draft from before it was asked for.
function makeVoices() {
  for (const c of lackingVoices(speakers.view)) drafts.delete(`${speakers.book}/${c.id}`);
  return speakersPost("voices", { characters: lackingVoices(speakers.view).map((c) => c.id),
    names: namesToCast(speakers.view).map((row) => row.name) });
}

// Make voices, and how many are being made.
function showMaking(view) {
  const lacking = [...lackingVoices(view), ...namesToCast(view)];
  const waiting = waitingKeys(shownGroups(view)).size;
  $("cast-voices").hidden = !lacking.length && !view.making.length;
  $("cast-make").hidden = !lacking.length;
  const notes = [];
  if (view.making.length) {
    notes.push(`Making voices for ${counted(view.making.length, "character")}.`
      + (view.active === null ? " Press Resume in the Library to run the job." : ""));
  }
  if (lacking.length) {
    notes.push(`For ${lacking.map((c) => c.name).join(", ")}. Takes about a minute, and half a minute more a character.`);
  }
  if (lacking.length && waiting) {
    notes.push(`${counted(waiting, "name")} ${waiting === 1 ? "waits" : "wait"} for an answer under Other names, `
      + `and ${waiting === 1 ? "gets" : "get"} no voice of ${waiting === 1 ? "its" : "their"} own.`);
  }
  setText($("cast-make-note"), notes.join(" "));
}

// A select of `[value, text]` pairs that keeps what was picked when the page is redrawn.
function picker(key, label, options) {
  const select = el("select");
  select.setAttribute("aria-label", label);
  select.append(...options.map(([value, text]) => option(value, text)));
  if (options.some(([value]) => value === speakers.chosen[key])) select.value = speakers.chosen[key];
  select.onchange = () => { speakers.chosen[key] = select.value; };
  return select;
}

function characters(view) {
  return view.cast.filter((row) => row.id);
}

function speakerOptions(view) {
  return [["", "Choose a speaker…"], [NARRATOR, "The narrator"], ...characters(view).map((c) => [c.id, c.name])];
}

// Runs one change at a time. `action` returns the server's reply, whose `again` is said.
async function speakersAction(action) {
  if (speakers.busy) return;
  speakers.busy = true;
  try {
    notice("");
    const reply = await action();
    if (reply && reply.again) showAgain(counted(reply.again, "part"));
  } catch (e) {
    notice(e.message);
  }
  speakers.busy = false;
  await refreshSpeakers();
}

function speakersPost(action, body) {
  return speakersAction(() => api("POST", `${speakersPath(speakers.book)}/${action}`, body));
}

function showAgain(what) {
  const run = noCard ? "" : " The queue has to run for that.";
  setText($("speakers-again-text"), `To be recorded again after that change: ${what}.${run}`);
  $("speakers-again").hidden = false;
}

function findSpeakers() {
  const setup = speakers.view.setup;
  const download = !!setup && setup.needed && !setup.running;
  if (download) {
    const narration = setup.narration ? " This also downloads about 11 GB of PyTorch and Qwen3-TTS that setup "
      + "installs for itself, and settings.json will then name that Python and those models." : "";
    if (!confirm(`Finding speakers needs Gemma, which is not set up: about 24 GB to download into ${setup.folder}.`
      + `${narration} Download it and then find the speakers?`)) return;
  }
  speakersPost("find", { confirm: download });
}

function turnOffSpeakers() {
  const path = `${speakersPath(speakers.book)}/off`;
  speakersAction(async () => {
    const { regenerate } = await api("POST", path, { preview: true });
    const what = regenerate ? `${counted(regenerate, "sentence")} would be generated again whole.`
      : "No sentence would be generated again.";
    if (!confirm(`Turn off speakers for this book? The narrator then reads every line. ${what}`)) return;
    await api("POST", path, { confirm: regenerate });
    if (regenerate) showAgain(counted(regenerate, "sentence"));
  });
}

function chapterTitles(view, numbers) {
  const titles = numbers.map((n) => (view.chapters.find((c) => c.number === n) || {}).title).filter(Boolean);
  const more = titles.length > 3 ? ` and ${number(titles.length - 3)} more` : "";
  return `In ${titles.slice(0, 3).join(", ")}${more}`;
}

// A Show lines button and the box it fills with the lines proposed under the row's name.
function linesToggle(view, row) {
  const key = nameKey(row.name);
  const lines = el("div", null, "name-lines");
  lines.hidden = !speakers.namesOpen.has(key);
  const toggle = button(lines.hidden ? "Show lines" : "Hide lines", () => {
    if (speakers.namesOpen.delete(key)) {
      lines.hidden = true;
      toggle.textContent = "Show lines";
      return;
    }
    speakers.namesOpen.add(key);
    lines.hidden = false;
    toggle.textContent = "Hide lines";
    fillNameLines(view, row, lines);
  });
  if (!lines.hidden) fillNameLines(view, row, lines);
  return [toggle, lines];
}

function answerGroup(group, names, answer) {
  return speakersPost("group", { main: group.main, names: names.map((n) => n.name), answer });
}

function groupRow(view, group) {
  const li = el("li", null, "cast-row");
  const about = el("div", null, "cast-about");
  const head = el("p");
  head.append(el("strong", group.main), " ", el("span", counted(group.lines, "line"), "muted"));
  about.append(head, el("p", `Gemma proposes ${group.names.length === 1 ? "this name" : "these names"} for `
    + `${group.main} too.`, "muted"));
  const actions = el("div", null, "cast-actions");
  if (group.names.length > 1) actions.append(button("Yes to all", () => answerGroup(group, group.names, "yes")));
  const list = el("ul", null, "cast group-names");
  list.append(...group.names.map((name) => {
    const item = el("li", null, "cast-row");
    const text = el("div", null, "cast-about");
    const line = el("p");
    line.append(el("strong", name.name), " ", el("span", counted(name.lines, "line"), "muted"));
    const where = chapterTitles(view, name.chapters);
    text.append(line, el("p", name.label ? `${where}. Yes gives ${group.main} these lines, and the label is not `
      + "added as a name." : `${where}. Yes adds it as another name of ${group.main}.`, "muted"));
    const [toggle, lines] = linesToggle(view, name);
    const buttons = el("div", null, "cast-actions");
    buttons.append(toggle, button("Yes", () => answerGroup(group, [name], "yes")),
      button("No", () => answerGroup(group, [name], "no")));
    item.append(text, buttons, lines);
    return item;
  }));
  li.append(about, actions, list);
  return li;
}

function showGroups(view) {
  const shown = shownGroups(view);
  $("groups").replaceChildren(...shown.map((g) => groupRow(view, g)));
  $("groups-box").hidden = !shown.length;
}

function castRow(view, row) {
  const li = el("li", null, "cast-row");
  const about = el("div", null, "cast-about");
  const head = el("p");
  head.append(el("strong", row.name), " ", el("span", counted(row.lines, "line"), "muted"));
  about.append(head);
  const actions = el("div", null, "cast-actions");
  let lines = null;  // a name's lines, shown on demand
  if (row.id) {
    const others = row.aliases.filter((a) => a !== row.name);
    if (others.length) about.append(el("p", `Also called ${others.join(", ")}`, "muted"));
    for (const v of row.voices) {
      const line = el("p", null, "cast-voice");
      line.append(playButton(`${row.name}’s voice ${voiceFrom(v)}`,
        `${voicePath(speakers.book)}/voices/${v.voice}.wav`),
      el("span", [v.description, voiceFrom(v)].filter(Boolean).join(" · "), "muted"));
      about.append(line);
    }
    if (!row.voices.length && view.making.includes(row.id)) {
      about.append(el("p", "Being given a voice.", "muted"));
    } else if (!row.voices.length && row.samples) {
      about.append(el("p", `No voice yet. ${counted(row.samples, "sample")} to choose from.`, "muted"));
    }
    const voices = view.play_only ? "Voice" : row.voices.length ? "Change voice" : "Choose a voice";
    actions.append(button(voices, () => showView("voice", speakers.book, row.id)));
  } else {
    about.append(el("p", chapterTitles(view, row.chapters), "muted"));
    let toggle;
    [toggle, lines] = linesToggle(view, row);
    actions.append(toggle);
    if (!view.play_only) {
      actions.append(button("Make a character", () => speakersPost("character", { name: row.name })));
    }
    if (!view.play_only && characters(view).length) {
      const select = picker(`name:${row.name}`, `The character ${row.name} is another name of`,
        [["", "Another name of…"], ...characters(view).map((c) => [c.id, c.name])]);
      actions.append(select, button("Add name", () => {
        if (select.value) speakersPost("name", { character: select.value, name: row.name });
        else notice(`Choose whose name “${row.name}” is first.`);
      }));
    }
  }
  if (!view.play_only) actions.append(button("Remove", () => removeFromCast(row)));
  li.append(about, actions);
  if (lines) li.append(lines);
  return li;
}

function removeFromCast(row) {
  const path = `${speakersPath(speakers.book)}/remove`;
  const who = row.id ? { character: row.id } : { name: row.name };
  speakersAction(async () => {
    const { regenerate } = await api("POST", path, { ...who, preview: true });
    const what = regenerate ? ` ${counted(regenerate, "part")} would be generated again.` : "";
    const names = row.id && row.aliases.length > 1 ? " with all its names" : "";
    if (!confirm(`Remove ${row.name}${names} from the cast? The narrator then reads its lines.${what}`)) return;
    await api("POST", path, { ...who, confirm: regenerate });
    if (regenerate) showAgain(counted(regenerate, "part"));
  });
}

function nameKey(name) {
  return name.split(/\s+/).filter(Boolean).join(" ").toLowerCase();
}

// The lines proposed under an uncast name, read when its row is opened and after each change.
async function fillNameLines(view, row, box) {
  const book = speakers.book;
  let reply;
  try {
    reply = await api("GET", `${speakersPath(book)}/names/${encodeURIComponent(row.name)}`);
  } catch (e) {
    notice(e.message);
    return;
  }
  if (book !== speakers.book) return;
  const listed = reply.chapters.reduce((n, c) => n + c.lines.length, 0);
  const children = [];
  if (listed < row.lines) {
    children.push(el("p", `${counted(listed, "line")} listed. The other ${number(row.lines - listed)} continue a `
      + "listed line and take its speaker.", "muted"));
  }
  if (listed) {
    const all = el("div", null, "mark changes");
    const select = picker(`name-all:${nameKey(row.name)}`, `Who speaks every line listed under ${row.name}`,
      speakerOptions(view));
    all.append(select, button(`Assign all ${counted(listed, "line")}`, () => {
      if (select.value) speakersPost("assign", { name: row.name, character: select.value });
      else notice("Choose who speaks the lines first.");
    }));
    children.push(all);
  }
  for (const c of reply.chapters) {
    const list = el("ul");
    list.append(...c.lines.map((line) => reviewLine(view, line)));
    children.push(el("h4", c.title), list);
  }
  box.replaceChildren(...children);
}

function showCast(view) {
  const shown = shownCast(view);
  const hidden = view.cast.length - shown.length - waitingKeys(shownGroups(view)).size;
  $("cast").replaceChildren(...shown.map((row) => castRow(view, row)));
  $("cast-empty").hidden = view.cast.length > 0;
  setText($("cast-hidden"), hidden ? `${counted(hidden, "speaker")} hidden.` : "");
}

function characterName(view, id) {
  if (id === NARRATOR) return "the book’s narrator";
  return (characters(view).find((c) => c.id === id) || {}).name || id;
}

function stretchText(view, s) {
  const from = s.from ? `From ${s.from}` : "From the start";
  if (!s.told) return `${from}: third person, read by the book’s narrator`;
  if (!s.name) return `${from}: no narrator named, read by the book’s narrator`;
  const who = s.character ? characterName(view, s.character) : `${s.name} (not a character yet)`;
  return `${from}: ${who}`;
}

// The paragraph and narrator selects of one chapter, read when the chapter is first opened.
async function fillMark(view, chapter, form) {
  const book = speakers.book;
  if (!speakers.paragraphs.has(chapter.id)) {
    try {
      const reply = await api("GET", `${speakersPath(book)}/chapters/${chapter.id}`);
      if (book !== speakers.book) return;
      speakers.paragraphs.set(chapter.id, reply.paragraphs);
    } catch (e) {
      notice(e.message);
      return;
    }
  }
  const paragraph = picker(`mark-at:${chapter.id}`, "The paragraph the narrator starts at", []);
  paragraph.append(...speakers.paragraphs.get(chapter.id).map(paragraphOption));
  if (speakers.chosen[`mark-at:${chapter.id}`]) paragraph.value = speakers.chosen[`mark-at:${chapter.id}`];
  const who = picker(`mark-who:${chapter.id}`, "Who narrates from there", [[NARRATOR, "The book’s narrator"],
    ...characters(view).map((c) => [c.id, c.name])]);
  form.replaceChildren(paragraph, who, button("Mark from here",
    () => speakersPost("narrator", { paragraph: paragraph.value, character: who.value })));
}

function showNarrators(view) {
  $("narrators").replaceChildren(...view.chapters.map((c) => {
    const box = el("details");
    const told = c.stretches.length + c.marks.length;
    box.append(el("summary", c.marks.length ? `${c.title} (marked)` : c.title));
    const list = el("ul", null, "stretches");
    list.append(...c.stretches.map((s) => el("li", stretchText(view, s))),
      ...c.marks.map((m) => el("li", `Marked from ${m.from}: ${characterName(view, m.character)}`)));
    if (!told) list.append(el("li", "No narrator named: read by the book’s narrator."));
    const form = el("div", null, "mark changes");
    box.append(list, form);
    box.addEventListener("toggle", () => {
      if (box.open) {
        speakers.open.add(c.id);
        fillMark(view, c, form);
      } else {
        speakers.open.delete(c.id);
      }
    });
    box.open = speakers.open.has(c.id);
    return box;
  }));
}

function reviewLine(view, line) {
  const li = el("li", null, "review-line");
  if (line.before) li.append(el("p", line.before, "muted before"));
  const text = el("p", null, "line-text");
  text.append(...line.text.map(([words, inside]) => (inside ? el("mark", words) : words)));
  const select = picker(`line:${line.id}`, `Who speaks ${line.id}`, speakerOptions(view));
  const row = el("div", null, "mark changes");
  row.append(el("span", line.id, "muted"), select, button("Assign", () => {
    if (select.value) speakersPost("assign", { quotation: line.id, character: select.value });
    else notice("Choose who speaks the line first.");
  }));
  li.append(text, row);
  return li;
}

function showReview(view, review) {
  $("review-empty").hidden = review.chapters.length > 0;
  $("review").replaceChildren(...review.chapters.map((c) => {
    const box = el("section", null, "review-chapter");
    const all = el("div", null, "mark");
    const select = picker(`chapter:${c.id}`, `Who speaks every unattributed line of ${c.title}`, speakerOptions(view));
    all.append(select, button(`Assign all ${counted(c.lines.length, "line")}`, () => {
      if (select.value) speakersPost("assign", { chapter: c.id, character: select.value });
      else notice("Choose who speaks the lines first.");
    }));
    const list = el("ul");
    list.append(...c.lines.map((line) => reviewLine(view, line)));
    box.append(el("h4", c.title), all, list);
    return box;
  }));
}

function setupSpeakers() {
  $("speakers-find").onclick = findSpeakers;
  $("cast-make").onclick = makeVoices;
  $("cast-min").value = String(minLines());
  $("cast-min").oninput = () => {
    const n = Number($("cast-min").value);
    if ($("cast-min").value === "" || !Number.isInteger(n) || n < 0) return;
    localStorage.setItem(MIN_LINES, String(n));
    if (!speakers.view) return;
    showGroups(speakers.view);
    showCast(speakers.view);
    showMaking(speakers.view);
  };
  $("speakers-off").onclick = turnOffSpeakers;
  $("speakers-stop").onclick = () => speakersAction(async () => { await api("POST", "/api/setup/stop"); });
  $("speakers-run").onclick = () => speakersAction(async () => { await api("POST", "/api/start"); });
  $("speakers-narrate").onclick = () => change(() => startNarration(speakers.book));
  setInterval(() => {
    if (!$("speakers").hidden && !speakers.busy && findingSpeakers(speakers.view)) refreshSpeakers();
  }, SPEAKERS_POLL_MS);
}
