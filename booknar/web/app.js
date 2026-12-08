"use strict";

const POLL_MS = 2000;
const $ = (id) => document.getElementById(id);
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
  const r = await fetch(path, init);
  const type = r.headers.get("Content-Type") || "";
  const data = type.startsWith("application/json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error(typeof data === "string" ? data.trim() : r.statusText);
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
  if (s.state === "idle" && !s.running) state = "Idle: press Start to run the queue";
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
  $("chapter").textContent = p ? `${p.chapter} ${p.title}`
    : designing && active ? `designing ${s.job.seeds.length} ${s.job.language} voices` : (active ? "starting" : "");
  $("chapter-count").textContent = p ? `${number(p.chapter_done)} / ${number(p.chapter_total)}` : "–";
  const run = p || s.plan;
  $("run-count").textContent = run ? `${number(run.run_done)} / ${number(run.run_total)}` : "–";
  $("realtime").textContent = p ? `${p.x_realtime_text}×` : "–";
  $("wps").textContent = p ? p.words_per_second_text : "–";
  $("eta").textContent = p && p.eta_text ? p.eta_text : "–";
  const g = s.gpu;
  $("gpu").textContent = !g ? "–" : g.error ? "unknown" : `${number(g.free_mb)} MB`;
  $("gpu").title = g && g.error ? g.error : g ? `${number(g.used_mb)} of ${number(g.total_mb)} MB in use` : "";
  $("line").textContent = p && p.line ? p.line : "";

  const log = $("log");
  const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 4;
  log.textContent = (s.log || []).join("\n");
  if (atEnd) log.scrollTop = log.scrollHeight;

  $("start").disabled = active;
  $("pause").disabled = !active || s.state === "pausing" || s.state === "stopping";
  $("stop").disabled = !active || s.state === "stopping";
}

function showQueue(q) {
  const body = $("jobs");
  body.replaceChildren();
  q.jobs.forEach((job, i) => {
    const tr = el("tr");
    if (job.id === q.active) tr.className = "active";
    tr.append(el("td", i + 1));
    const name = el("td", job.title);
    name.title = job.book;
    if (job.id === q.active) name.append(el("span", "running", "tag"));
    if (job.kind === "design") {
      tr.append(name, el("td", `voice design, ${job.seeds.length} ${job.language}`), el("td", "–"));
    } else {
      tr.append(name, el("td", job.chapters || "all"), el("td", job.batch));
    }
    const actions = el("td", null, "actions");
    const up = el("button", "↑");
    up.title = "Move up";
    up.disabled = i === 0;
    up.onclick = () => change(() => api("POST", `/api/queue/${job.id}/move`, { index: i - 1 }));
    const down = el("button", "↓");
    down.title = "Move down";
    down.disabled = i === q.jobs.length - 1;
    down.onclick = () => change(() => api("POST", `/api/queue/${job.id}/move`, { index: i + 1 }));
    const remove = el("button", "Remove", "danger");
    remove.disabled = job.id === q.active;
    remove.onclick = () => change(() => api("DELETE", `/api/queue/${job.id}`));
    actions.append(up, down, remove);
    tr.append(actions);
    body.append(tr);
  });
  $("empty").hidden = q.jobs.length > 0;
}

async function refresh() {
  try {
    const [s, q] = await Promise.all([api("GET", "/api/status"), api("GET", "/api/queue")]);
    showStatus(s);
    showQueue(q);
  } catch (e) {
    $("state").textContent = `The server is not answering: ${e.message}`;
    $("state").className = "state bad";
  }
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

function showView(name) {
  for (const tab of document.querySelectorAll(".tab")) {
    tab.setAttribute("aria-pressed", String(tab.dataset.view === name));
  }
  for (const view of document.querySelectorAll(".view")) view.hidden = view.id !== name;
  history.replaceState(null, "", name === "progress" ? location.pathname : `#${name}`);
  if (name === "queue") loadBooks();
  if (name === "listen" && !listen.loaded) {
    listen.loaded = true;
    loadListen();
  }
  if (name === "voice") loadVoice();
}

document.addEventListener("DOMContentLoaded", () => {
  for (const tab of document.querySelectorAll(".tab")) tab.onclick = () => showView(tab.dataset.view);
  $("start").onclick = () => change(() => api("POST", "/api/start"));
  $("pause").onclick = () => change(() => api("POST", "/api/pause"));
  $("stop").onclick = () => change(() => api("POST", "/api/stop"));
  $("add-book").addEventListener("input", showContents);
  $("add").addEventListener("submit", (event) => {
    event.preventDefault();
    const job = {
      book: $("add-book").value.trim(),
      chapters: $("add-chapters").value.trim() || null,
      batch: Number($("add-batch").value),
    };
    change(async () => {
      await api("POST", "/api/queue", job);
      if ($("add-chapters").value.trim() === (job.chapters || "")) $("add-chapters").value = "";
    });
  });
  setupListen();
  setupVoice();
  showView(["#queue", "#listen", "#voice"].includes(location.hash) ? location.hash.slice(1) : "progress");
  refresh();
  setInterval(refresh, POLL_MS);
});

// Listen: play a book's narrated chapters with the current sentence highlighted.

const LISTEN_POLL_MS = 10000;
const POSITION = "booknar.listen";
const BACK_WITHIN_S = 3;
const listen = {
  book: null, contents: null, chapter: null, sentences: [], current: -1, loaded: false, loads: 0, playing: false,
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
  $("listen-message").textContent = text || "";
  $("listen-message").hidden = !text;
}

async function loadListen() {
  let list = [];
  try {
    list = (await api("GET", "/api/books")).books;
  } catch (e) {
    listenMessage(e.message);
  }
  const select = $("listen-book");
  select.replaceChildren(...list.map((b) => {
    const o = el("option", `${b.title} (${b.book})`);
    o.value = b.book;
    return o;
  }));
  if (!list.length) {
    listenMessage("No books yet. Import one with run.ps1 import.");
    return;
  }
  const saved = savedPosition();
  const name = list.some((b) => b.book === saved.book) ? saved.book : list[0].book;
  select.value = name;
  await openBook(name, saved.book === name ? saved.sentence : null);
}

function bookPath(name) {
  return `/api/listen/${encodeURIComponent(name)}`;
}

async function openBook(name, sentenceId) {
  listen.book = name;
  listen.contents = null;
  listen.chapter = null;
  listen.sentences = [];
  listen.current = -1;
  $("audio").removeAttribute("src");
  $("listen-text").replaceChildren();
  try {
    listen.contents = await api("GET", bookPath(name));
  } catch (e) {
    listenMessage(e.message);
    showChapters();
    return;
  }
  listenMessage("");
  showChapters();
  const playable = listen.contents.chapters.filter((c) => c.complete);
  if (!playable.length) {
    listenMessage("No chapter of this book is narrated and encoded yet.");
    return;
  }
  const wanted = sentenceId ? sentenceId.split(".")[0] : null;
  const first = playable.find((c) => c.id === wanted) || playable.find((c) => !c.front_matter) || playable[0];
  await openChapter(first.id, first.id === wanted ? sentenceId : null, false);
}

function showChapters() {
  const list = $("listen-chapters");
  const chapters = listen.contents ? listen.contents.chapters : [];
  list.replaceChildren(...chapters.map((c) => {
    const li = el("li");
    const b = el("button", c.title, "link");
    b.disabled = !c.complete;
    if (!c.complete) b.title = "Not narrated and encoded yet";
    b.onclick = () => openChapter(c.id, null, true);
    if (listen.chapter && c.id === listen.chapter.id) li.className = "current";
    if (c.front_matter) li.classList.add("front");
    li.append(b);
    return li;
  }));
  const at = neighbors();
  $("prev-chapter").disabled = !at.prev;
  $("next-chapter").disabled = !at.next;
}

function neighbors() {
  if (!listen.contents || !listen.chapter) return {};
  const playable = listen.contents.chapters.filter((c) => c.complete);
  const n = listen.chapter.number;
  return {
    prev: playable.filter((c) => c.number < n).pop(),
    next: playable.find((c) => c.number > n),
  };
}

function audioUrl(chapter) {
  const file = chapter.file.split("/").pop();
  return `${bookPath(listen.book)}/audio/${encodeURIComponent(file)}?v=${encodeURIComponent(chapter.version || "")}`;
}

async function openChapter(id, sentenceId, play) {
  let chapter;
  try {
    chapter = await api("GET", `${bookPath(listen.book)}/${encodeURIComponent(id)}`);
  } catch (e) {
    notice(e.message);
    return;
  }
  if (!chapter.complete) {
    notice(`${chapter.title} is not narrated and encoded yet.`);
    return;
  }
  listen.chapter = chapter;
  showText(chapter);
  showChapters();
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
      savePosition();
    }
  }
  const duration = listen.chapter ? listen.chapter.duration_s : 0;
  const seek = $("seek");
  seek.max = String(duration);
  if (document.activeElement !== seek) seek.value = String(t);
  $("clock").textContent = `${clockText(t)} / ${clockText(duration)}`;
  $("flag").disabled = !listen.sentences[listen.current] || listen.sentences[listen.current].el.classList.contains("flagged");
}

function tick() {
  sync();
  if (!$("audio").paused) requestAnimationFrame(tick);
}

function backParagraph() {
  const s = listen.sentences[Math.max(listen.current, 0)];
  if (!s) return;
  const starts = listen.chapter.paragraphs.map((p) => p.start_s);
  const t = $("audio").currentTime;
  const target = t - starts[s.paragraph] >= BACK_WITHIN_S || s.paragraph === 0
    ? starts[s.paragraph] : starts[s.paragraph - 1];
  seekTo(target, false);
}

async function flagCurrent() {
  const s = listen.sentences[listen.current];
  if (!s) return;
  try {
    const r = await api("POST", "/api/flag", { book: listen.book, sentence: s.id });
    s.el.classList.add("flagged");
    notice(r.queued
      ? `Flagged ${s.id}. Queued as job ${r.job.id}: press Start to make it again.`
      : `Flagged ${s.id}. Job ${r.job.id} in the queue will make it again.`);
    sync();
  } catch (e) {
    notice(e.message);
  }
}

async function refreshListen(force) {
  if (!listen.book || !listen.chapter || ($("listen").hidden && !force)) return;
  let contents;
  let chapter;
  try {
    [contents, chapter] = await Promise.all([
      api("GET", bookPath(listen.book)),
      api("GET", `${bookPath(listen.book)}/${encodeURIComponent(listen.chapter.id)}`),
    ]);
  } catch (e) {
    return;
  }
  listen.contents = contents;
  if (!chapter.complete) {
    showChapters();
    return;
  }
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
  showChapters();
}

function setupListen() {
  const audio = $("audio");
  $("listen-book").onchange = () => {
    const saved = savedPosition();
    const name = $("listen-book").value;
    openBook(name, saved.book === name ? saved.sentence : null);
  };
  $("play").onclick = () => (audio.paused ? audio.play().catch((e) => notice(e.message)) : audio.pause());
  $("back-paragraph").onclick = backParagraph;
  $("prev-chapter").onclick = () => { const c = neighbors().prev; if (c) openChapter(c.id, null, !audio.paused); };
  $("next-chapter").onclick = () => { const c = neighbors().next; if (c) openChapter(c.id, null, !audio.paused); };
  $("flag").onclick = flagCurrent;
  $("seek").oninput = () => seekTo(Number($("seek").value), false);
  audio.addEventListener("play", () => {
    listen.playing = true;
    $("play").textContent = "Pause";
    requestAnimationFrame(tick);
  });
  audio.addEventListener("pause", () => {
    if (!audio.error) listen.playing = false;
    $("play").textContent = "Play";
    sync();
  });
  // A file encoded again under a playing page fails its next request; reload it at the same sentence.
  audio.addEventListener("error", () => refreshListen(true));
  audio.addEventListener("seeked", sync);
  audio.addEventListener("timeupdate", sync);
  audio.addEventListener("ended", () => { const c = neighbors().next; if (c) openChapter(c.id, null, true); });
  setInterval(refreshListen, LISTEN_POLL_MS);
}

// Voice: design narrator candidates for a book and choose one.

const VOICE_POLL_MS = 5000;
// items: seed to that candidate's list entry, kept so a playing clip is not replaced.
const voice = { book: null, view: null, shownNarrator: null, items: new Map(), choosing: null, prefilled: false };

function voicePath(name) {
  return `/api/voice/${encodeURIComponent(name)}`;
}

function voiceMessage(text) {
  $("voice-message").textContent = text || "";
  $("voice-message").hidden = !text;
}

async function loadVoice() {
  let list = [];
  try {
    list = (await api("GET", "/api/books")).books;
  } catch (e) {
    voiceMessage(e.message);
  }
  const select = $("voice-book");
  const keep = voice.book || select.value;
  select.replaceChildren(...list.map((b) => {
    const o = el("option", `${b.title} (${b.book})`);
    o.value = b.book;
    return o;
  }));
  if (!list.length) {
    voiceMessage("No books yet. Import one with run.ps1 import.");
    return;
  }
  const name = list.some((b) => b.book === keep) ? keep
    : list.some((b) => b.book === listen.book) ? listen.book : list[0].book;
  select.value = name;
  await openVoice(name);
}

async function openVoice(name) {
  if (voice.book !== name) {
    voice.book = name;
    voice.shownNarrator = null;
    voice.items = new Map();
    $("candidates").replaceChildren();
    voice.prefilled = false;
    voice.choosing = null;
    $("voice-confirm").hidden = true;
    $("design-description").value = "";
    $("design-line").value = "";
  }
  await refreshVoice(true);
}

async function refreshVoice(force) {
  if (!voice.book || ($("voice").hidden && !force)) return;
  let view;
  try {
    view = await api("GET", voicePath(voice.book));
  } catch (e) {
    voiceMessage(e.message);
    return;
  }
  if (view.book !== voice.book) return;
  voiceMessage("");
  voice.view = view;
  showLanguages(view.languages);
  if (!voice.prefilled) {
    voice.prefilled = true;
    const from = view.narrator || view.candidates[view.candidates.length - 1];
    if (from) {
      $("design-description").value = from.description || "";
      $("design-line").value = from.ref_text || "";
      if (from.language) $("design-language").value = from.language;
    }
  }
  countWords();
  showDesignJobs(view);
  showNarrator(view);
  showCandidates(view);
}

function showLanguages(languages) {
  const select = $("design-language");
  if (select.options.length === languages.length) return;
  select.replaceChildren(...languages.map((l) => {
    const o = el("option", l);
    o.value = l;
    return o;
  }));
  select.value = languages.includes("English") ? "English" : languages[0];
}

function showNarrator(view) {
  const box = $("voice-current");
  const n = view.narrator;
  const key = JSON.stringify(n);
  if (key === voice.shownNarrator) {
    const done = $("voice-done");
    if (done) done.textContent = narratorFigures(n, view.done);
    return;
  }
  voice.shownNarrator = key;
  if (!n) {
    box.replaceChildren(el("p", "This book has no narrator yet. Design voices below and choose one.", "muted"));
    return;
  }
  const audio = el("audio");
  audio.controls = true;
  audio.preload = "none";
  audio.src = `${voicePath(voice.book)}/narrator.wav`;
  box.replaceChildren(
    el("p", n.description),
    el("p", `“${n.ref_text}”`, "line"),
    audio,
    el("p", narratorFigures(n, view.done), "muted"));
  box.lastChild.id = "voice-done";
}

function narratorFigures(n, done) {
  return `Seed ${n.seed}, ${n.model}. ${number(done)} sentences narrated with this voice.`;
}

// Entries are added and updated in place, newest first; an existing entry's audio is never replaced.
function showCandidates(view) {
  const list = $("candidates");
  $("voice-empty").hidden = view.candidates.length > 0;
  const seeds = new Set(view.candidates.map((c) => c.seed));
  for (const [seed, item] of voice.items) {
    if (!seeds.has(seed)) {
      item.li.remove();
      voice.items.delete(seed);
    }
  }
  for (const c of view.candidates) {
    let item = voice.items.get(c.seed);
    if (!item) {
      const li = el("li");
      const audio = el("audio");
      audio.controls = true;
      audio.preload = "none";
      audio.src = `${voicePath(voice.book)}/candidates/${c.seed}.wav`;
      const use = el("button");
      li.append(
        el("p", `Seed ${c.seed} · ${c.language} · ${c.duration_s.toFixed(2)} s`, "meta"),
        el("p", c.description),
        el("p", `“${c.ref_text}”`, "line"),
        audio,
        use);
      const later = [...voice.items.keys()].filter((s) => s > c.seed).sort((a, b) => a - b)[0];
      list.insertBefore(li, later === undefined ? list.firstChild : voice.items.get(later).li.nextSibling);
      item = { li, use };
      voice.items.set(c.seed, item);
    }
    item.li.className = c.current ? "current" : "";
    item.use.textContent = c.current ? "In use" : "Use this voice";
    item.use.disabled = c.current;
    item.use.onclick = () => chooseVoice(c);
  }
}

function showDesignJobs(view) {
  const list = $("voice-jobs");
  list.replaceChildren(...view.jobs.map((j) => {
    const running = j.id === view.active ? ", running" : ", queued: press Start to run it";
    return el("li", `Job ${j.id}: ${j.seeds.length} ${j.language} candidates, seeds ${j.seeds[0]}–${j.seeds[j.seeds.length - 1]}${running}`);
  }));
}

function chooseVoice(c) {
  if (c.regenerate > 0) {
    voice.choosing = c;
    $("voice-confirm-text").textContent =
      `${number(c.regenerate)} sentences narrated with the current voice would be generated again with seed ${c.seed}'s voice. Switch?`;
    $("voice-confirm").hidden = false;
    $("voice-switch").focus();
    return;
  }
  switchVoice(c, 0);
}

async function switchVoice(c, confirm) {
  $("voice-confirm").hidden = true;
  voice.choosing = null;
  try {
    const r = await api("POST", "/api/voice/choose", { book: voice.book, seed: c.seed, confirm });
    notice(r.regenerate
      ? `Seed ${c.seed} is the narrator now. ${number(r.regenerate)} sentences will be generated again when the book is next narrated.`
      : `Seed ${c.seed} is the narrator now.`);
  } catch (e) {
    notice(e.message);
  }
  await refreshVoice(true);
}

function countWords() {
  const words = $("design-line").value.trim().split(/\s+/).filter(Boolean).length;
  const span = $("design-words");
  span.textContent = words ? `(${words} words)` : "";
  span.className = words && (words < 10 || words > 20) ? "warn" : "";
  span.title = span.className ? "A line of 10 to 20 words gives the narrator a clip of about 4 to 8 s" : "";
}

function setupVoice() {
  $("voice-book").onchange = () => openVoice($("voice-book").value);
  $("design-line").addEventListener("input", countWords);
  $("voice-switch").onclick = () => { const c = voice.choosing; if (c) switchVoice(c, c.regenerate); };
  $("voice-cancel").onclick = () => { voice.choosing = null; $("voice-confirm").hidden = true; };
  $("design").addEventListener("submit", (event) => {
    event.preventDefault();
    const job = {
      book: voice.book,
      description: $("design-description").value.trim(),
      ref_text: $("design-line").value.trim(),
      language: $("design-language").value,
      count: Number($("design-count").value),
    };
    (async () => {
      try {
        const r = await api("POST", "/api/voice/design", job);
        notice(`Queued as job ${r.id}: seeds ${r.seeds[0]}–${r.seeds[r.seeds.length - 1]}. Press Start to design them.`);
      } catch (e) {
        notice(e.message);
      }
      await refresh();
      await refreshVoice(true);
    })();
  });
  setInterval(refreshVoice, VOICE_POLL_MS);
}
