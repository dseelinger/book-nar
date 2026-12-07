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
  waiting: "Waiting for Elite Dangerous",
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
  if (s.elite && s.elite.running) {
    const since = s.elite.since ? ` since ${s.elite.since}` : "";
    if (s.state === "waiting") state = `Paused, Elite running${since}`;
    else if (s.state === "running") state = `Running. Elite running${since}: the worker stops before its next batch`;
    else state = `${state}. Elite running${since}`;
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
  $("chapter").textContent = p ? `${p.chapter} ${p.title}` : (active ? "starting" : "");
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
    tr.append(name, el("td", job.chapters || "all"), el("td", job.batch));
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
  if (name === "queue") loadBooks();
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
  showView(location.hash === "#queue" ? "queue" : "progress");
  refresh();
  setInterval(refresh, POLL_MS);
});
