// QuickMockup frontend: talks to the JSON API in app.py. No build step.

"use strict";

const POLL_MS = 1500;
const MAX_GALLERY = 60;

const state = {
  templates: [],
  artworks: [],
  batches: [],
  selected: { templates: new Set(), artworks: new Set() },
  files: new Map(),        // batch id -> output paths
  filesFetched: new Map(), // batch id -> status when files were last fetched
};

// Helpers

const $ = (selector) => document.querySelector(selector);

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value == null || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  el.append(...present(children));
  return el;
}

// Drop the null/false left by `condition && child`.
const present = (children) => children.flat().filter((c) => c != null && c !== false);

async function api(method, url, body) {
  const options = { method };
  if (body !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  const response = await fetch(url, options);
  if (!response.ok) throw new Error(await errorText(response));
  return response.status === 204 ? null : response.json();
}

async function errorText(response) {
  try {
    const { detail } = await response.json();
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return detail.map((d) => d.msg).join("; ");
    if (detail?.rejected) return detail.rejected.map((r) => `${r.filename}: ${r.error}`).join("; ");
    return JSON.stringify(detail);
  } catch {
    return `${response.status} ${response.statusText}`;
  }
}

function toast(message, isError = false) {
  const el = h("div", { class: isError ? "toast error" : "toast" }, message);
  $("#toasts").append(el);
  setTimeout(() => el.remove(), isError ? 8000 : 4000);
}

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

function formatBytes(bytes) {
  const units = ["B", "KB", "MB", "GB"];
  let i = 0;
  while (bytes >= 1024 && i < units.length - 1) { bytes /= 1024; i++; }
  return `${bytes.toFixed(i && bytes < 10 ? 1 : 0)} ${units[i]}`;
}

function since(iso) {
  const seconds = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
  if (seconds < 60) return `${Math.round(seconds)}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${Math.round(seconds % 60)}s`;
  return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`;
}

function when(iso) {
  const date = new Date(iso);
  const sameDay = date.toDateString() === new Date().toDateString();
  return sameDay ? date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
                 : date.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}

const encodePath = (path) => path.split("/").map(encodeURIComponent).join("/");

function setSrc(img, src) {
  if (img.getAttribute("src") !== src) img.setAttribute("src", src);
}

// Keep a container's children in step with a list of records, reusing
// existing elements so images don't reload on every poll.
function sync(container, items, build, update) {
  const existing = new Map([...container.children].map((el) => [el.dataset.id, el]));
  items.forEach((item, index) => {
    let el = existing.get(item.id);
    if (!el) {
      el = build(item);
      el.dataset.id = item.id;
    }
    existing.delete(item.id);
    update(el, item);
    if (container.children[index] !== el) container.insertBefore(el, container.children[index] || null);
  });
  existing.forEach((el) => el.remove());
}

// Uploads

function upload(kind, file) {
  const field = kind === "templates" ? "file" : "files";
  const bar = h("span");
  const pct = h("span", { class: "pct" }, "0%");
  const row = h("div", { class: "upload-row" },
    h("span", { class: "name", title: file.name }, file.name), h("div", { class: "bar" }, bar), pct);
  $(`#${kind}-uploads`).append(row);

  const form = new FormData();
  form.append(field, file, file.name);
  const xhr = new XMLHttpRequest();
  xhr.open("POST", `/${kind}`);
  xhr.upload.onprogress = (e) => {
    if (!e.lengthComputable) return;
    const p = Math.round((e.loaded / e.total) * 100);
    bar.style.width = `${p}%`;
    pct.textContent = p < 100 ? `${p}%` : "saving";
  };
  const fail = (message) => {
    row.classList.add("error");
    row.querySelector(".bar").classList.add("failed");
    pct.textContent = "failed";
    toast(`${file.name}: ${message}`, true);
    setTimeout(() => row.remove(), 6000);
  };
  xhr.onerror = () => fail("network error");
  xhr.onload = async () => {
    if (xhr.status >= 400) {
      fail(await errorText(new Response(xhr.responseText, { status: xhr.status })));
      return;
    }
    const body = JSON.parse(xhr.responseText);
    const records = kind === "templates" ? [body] : body.artworks;
    // New artwork is selected straight away; templates once they're ready.
    if (kind === "artworks") records.forEach((r) => state.selected.artworks.add(r.id));
    else if (body.status === "preparing") pendingTemplateSelection.add(body.id);
    else if (body.status === "ready") state.selected.templates.add(body.id);
    for (const r of body.rejected || []) toast(`${r.filename}: ${r.error}`, true);
    row.remove();
    refresh();
  };
  xhr.send(form);
}

const pendingTemplateSelection = new Set();

function setUpDropzone(zone) {
  const kind = zone.dataset.kind;
  const input = zone.querySelector("input");
  input.addEventListener("change", () => {
    [...input.files].forEach((f) => upload(kind, f));
    input.value = "";
  });
  zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("over"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("over"));
  zone.addEventListener("drop", (e) => {
    e.preventDefault();
    zone.classList.remove("over");
    [...e.dataTransfer.files].forEach((f) => upload(kind, f));
  });
}

// Templates

function buildTemplateCard(template) {
  const card = h("div", { class: "card" },
    h("div", { class: "thumb" }),
    h("span", { class: "check", "aria-hidden": "true" }, "✓"),
    h("div", { class: "card-tools" },
      h("button", { class: "icon view", title: "View", onclick: (e) => {
        e.stopPropagation();
        openTemplate(card.dataset.id);
      } }, "⤢"),
      h("button", { class: "icon danger", title: "Delete", onclick: (e) => {
        e.stopPropagation();
        remove("templates", card.dataset.id, card.querySelector(".title").textContent);
      } }, "×")),
    h("div", { class: "meta" }));
  card.addEventListener("click", () => {
    const t = state.templates.find((x) => x.id === card.dataset.id);
    if (t?.status === "ready") toggle("templates", t.id);
  });
  return card;
}

function updateTemplateCard(card, t) {
  const ready = t.status === "ready";
  card.classList.toggle("selectable", ready);
  card.classList.toggle("selected", state.selected.templates.has(t.id));
  card.querySelector(".check").hidden = !ready;
  card.querySelector(".view").hidden = !ready;

  const thumb = card.querySelector(".thumb");
  if (ready) {
    let img = thumb.querySelector("img");
    if (!img) thumb.replaceChildren(img = h("img", { alt: "", loading: "lazy" }));
    setSrc(img, `/templates/${t.id}/thumbnail`);
  } else {
    if (thumb.dataset.state !== t.status) {
      thumb.replaceChildren(t.status === "preparing" ? h("div", { class: "spinner" }) : h("span", {}, "!"));
    }
  }
  thumb.dataset.state = t.status;

  const status =
    t.status === "preparing" ? h("span", { class: "badge" }, h("span", { class: "spinner" }),
                                 `Preparing… ${since(t.created)}`)
    : t.status === "failed" ? h("span", { class: "badge failed" }, "Failed")
    : h("span", { class: "badge ok" }, "Ready");
  const slots = t.smart_objects || [];
  card.querySelector(".meta").replaceChildren(...present([
    h("div", { class: "title", title: t.filename }, t.filename),
    ready && h("div", { class: "sub" }, `${t.width}×${t.height} · ${formatBytes(t.bytes)}`),
    ready && h("div", { class: "sub", title: slots.join(", ") },
      slots.length ? `Smart object: ${slots.join(", ")}` : "No visible smart object"),
    status,
    t.warnings?.length > 0 && h("div", { class: "warnings", title: t.warnings.join("\n") },
      `⚠ ${plural(t.warnings.length, "warning")}`),
    t.error && h("div", { class: "error" }, t.error)]));
}

// Artworks

function buildArtworkCard() {
  const card = h("div", { class: "card selectable" },
    h("div", { class: "thumb checker" }, h("img", { alt: "", loading: "lazy" })),
    h("span", { class: "check", "aria-hidden": "true" }, "✓"),
    h("div", { class: "card-tools" },
      h("button", { class: "icon danger", title: "Delete", onclick: (e) => {
        e.stopPropagation();
        remove("artworks", card.dataset.id, card.querySelector(".title").textContent);
      } }, "×")),
    h("div", { class: "meta" }));
  card.addEventListener("click", () => toggle("artworks", card.dataset.id));
  return card;
}

function updateArtworkCard(card, a) {
  card.classList.toggle("selected", state.selected.artworks.has(a.id));
  setSrc(card.querySelector("img"), `/artworks/${a.id}/thumbnail`);
  card.querySelector(".meta").replaceChildren(
    h("div", { class: "title", title: a.filename }, a.filename),
    h("div", { class: "sub" },
      `${a.width}×${a.height} · ${formatBytes(a.bytes)}${a.has_alpha ? " · transparent" : ""}`));
}

// Selection

function toggle(kind, id) {
  const set = state.selected[kind];
  set.has(id) ? set.delete(id) : set.add(id);
  render();
}

function selectAll(kind, on) {
  const set = state.selected[kind];
  set.clear();
  if (on) {
    state[kind].filter((r) => kind !== "templates" || r.status === "ready")
      .forEach((r) => set.add(r.id));
  }
  render();
}

function pruneSelection() {
  const ready = new Set(state.templates.filter((t) => t.status === "ready").map((t) => t.id));
  for (const id of pendingTemplateSelection) {
    const t = state.templates.find((x) => x.id === id);
    if (!t || t.status !== "preparing") {
      if (t?.status === "ready") state.selected.templates.add(id);
      if (t?.status === "failed") toast(`${t.filename} could not be prepared: ${t.error}`, true);
      pendingTemplateSelection.delete(id);
    }
  }
  for (const id of state.selected.templates) if (!ready.has(id)) state.selected.templates.delete(id);
  const artworks = new Set(state.artworks.map((a) => a.id));
  for (const id of state.selected.artworks) if (!artworks.has(id)) state.selected.artworks.delete(id);
}

async function remove(kind, id, name) {
  if (!confirm(`Delete ${name}?`)) return;
  try {
    await api("DELETE", `/${kind}/${id}`);
    state.selected[kind]?.delete(id);
    refresh();
  } catch (err) {
    toast(err.message, true);
  }
}

// Render form

function updateRenderForm() {
  const t = state.selected.templates.size;
  const a = state.selected.artworks.size;
  const button = $("#render-button");
  button.disabled = !(t && a);
  button.textContent = t && a ? `Render ${plural(t * a, "mockup")}` : "Render";
  $("#render-summary").textContent = t && a
    ? `${plural(t, "template")} × ${plural(a, "artwork")}`
    : "Select at least one ready template and one artwork.";
}

async function startBatch() {
  const button = $("#render-button");
  button.disabled = true;
  try {
    const batch = await api("POST", "/batches", {
      template_ids: [...state.selected.templates],
      artwork_ids: [...state.selected.artworks],
      margin: Number($("#margin").value) / 100,
      format: document.querySelector("input[name=format]:checked").value,
    });
    toast(`Rendering ${plural(batch.total, "mockup")}…`);
    await refresh();
    $("#batches-panel").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (err) {
    toast(err.message, true);
  } finally {
    updateRenderForm();
  }
}

// Batches

function batchTitle(b) {
  const names = b.template_ids.map((id) => state.templates.find((t) => t.id === id)?.filename);
  const known = names.filter(Boolean);
  const templates = known.length === names.length && known.length <= 2
    ? known.join(", ") : plural(names.length, "template");
  return `${templates} × ${plural(b.artwork_ids.length, "artwork")}`;
}

function buildBatch(b) {
  return h("div", { class: "batch" },
    h("div", { class: "batch-head" },
      h("span", { class: "what" }), h("span", { class: "when" }), h("span", { class: "status" }),
      h("div", { class: "batch-actions" },
        h("a", { class: "button download", download: true }, "Download ZIP"),
        h("button", { class: "secondary delete", onclick: () => remove("batches", b.id, "this batch") },
          "Delete"))),
    h("div", { class: "bar" }, h("span")),
    h("div", { class: "stats" }),
    h("ul", { class: "errors" }),
    h("div", { class: "outputs" }));
}

function updateBatch(el, b) {
  const active = b.status === "queued" || b.status === "running";
  const finished = b.completed + b.failed;
  el.querySelector(".what").textContent = batchTitle(b);
  el.querySelector(".when").textContent = when(b.created);
  el.querySelector(".status").replaceChildren(
    active ? h("span", { class: "badge" }, h("span", { class: "spinner" }),
               b.status === "queued" ? "Queued" : "Rendering")
    : b.status === "done" ? h("span", { class: "badge ok" }, b.failed ? "Done with errors" : "Done")
    : h("span", { class: "badge failed" }, "Failed"));

  const download = el.querySelector(".download");
  download.hidden = b.status !== "done";
  download.href = `/batches/${b.id}/download`;
  el.querySelector(".delete").disabled = b.status === "running";

  const bar = el.querySelector(".bar");
  bar.className = `bar ${b.status === "done" ? "ok" : b.status === "failed" ? "failed" : ""}`;
  bar.firstChild.style.width = `${b.total ? (finished / b.total) * 100 : 0}%`;

  const seconds = b.seconds ?? (b.started ? (Date.now() - Date.parse(b.started)) / 1000 : null);
  el.querySelector(".stats").textContent = [
    `${finished} / ${b.total} rendered`,
    b.failed ? `${b.failed} failed` : null,
    seconds != null ? `${seconds.toFixed(1)}s` : null,
    `${b.format.toUpperCase()}${b.margin ? `, ${Math.round(b.margin * 100)}% margin` : ""}`,
  ].filter(Boolean).join(" · ");

  el.querySelector(".errors").replaceChildren(
    ...(b.error ? [h("li", {}, b.error)] : []),
    ...b.errors.map((e) => {
      const t = state.templates.find((x) => x.id === e.template_id)?.filename ?? e.template_id;
      const a = state.artworks.find((x) => x.id === e.artwork_id)?.filename ?? e.artwork_id;
      return h("li", {}, `${a} in ${t}: ${e.error}`);
    }));

  updateOutputs(el.querySelector(".outputs"), b);
}

function updateOutputs(container, b) {
  const files = state.files.get(b.id) || [];
  const shown = files.slice(0, MAX_GALLERY);
  const items = shown.map((path) => ({ id: path, path }));
  sync(container, items,
    (item) => h("button", { class: "output", title: item.path,
                            onclick: () => openOutput(b.id, item.path) },
      h("div", { class: "thumb" }, h("img", { alt: "", loading: "lazy",
                                              src: `/batches/${b.id}/thumbnails/${encodePath(item.path)}` })),
      h("span", {}, item.path)),
    () => {});
  const more = files.length - shown.length;
  let note = container.nextElementSibling;
  if (!note?.classList.contains("more")) {
    note = h("small", { class: "more" });
    container.after(note);
  }
  note.textContent = more > 0 ? `+ ${more} more in the ZIP` : "";
}

async function fetchFiles(batches) {
  // Running batches gain files every poll; finished ones need one last fetch.
  const due = batches.filter((b) => b.status === "running"
    || (state.filesFetched.get(b.id) !== b.status && b.status !== "queued"));
  await Promise.all(due.map(async (b) => {
    try {
      state.files.set(b.id, await api("GET", `/batches/${b.id}/files`));
      state.filesFetched.set(b.id, b.status);
    } catch { /* deleted meanwhile */ }
  }));
}

// Viewer

const viewer = {
  el: null,
  items: [], // { title, src, outlineSrc? }
  index: 0,
};

function showViewer(items, index) {
  viewer.items = items;
  viewer.index = index;
  drawViewer();
  if (!viewer.el.open) viewer.el.showModal();
}

function drawViewer() {
  const item = viewer.items[viewer.index];
  const outline = $("#viewer-outline");
  outline.hidden = !item.outlineSrc;
  const src = item.outlineSrc && outline.querySelector("input").checked ? item.outlineSrc : item.src;
  setSrc($("#viewer-image"), src);
  $("#viewer-title").textContent = item.title;
  $("#viewer-open").href = src;
  viewer.el.querySelector(".prev").hidden = viewer.index === 0;
  viewer.el.querySelector(".next").hidden = viewer.index >= viewer.items.length - 1;
}

function step(delta) {
  const next = viewer.index + delta;
  if (next < 0 || next >= viewer.items.length) return;
  viewer.index = next;
  drawViewer();
}

function openTemplate(id) {
  const ready = state.templates.filter((t) => t.status === "ready");
  const items = ready.map((t) => ({
    title: t.filename,
    src: `/templates/${t.id}/preview`,
    outlineSrc: `/templates/${t.id}/preview?placements=true`,
  }));
  showViewer(items, Math.max(0, ready.findIndex((t) => t.id === id)));
}

function openOutput(batchId, path) {
  const files = state.files.get(batchId) || [];
  const items = files.map((p) => ({ title: p, src: `/batches/${batchId}/files/${encodePath(p)}` }));
  showViewer(items, Math.max(0, files.indexOf(path)));
}

// Refresh loop

function render() {
  pruneSelection();
  sync($("#templates-grid"), state.templates, buildTemplateCard, updateTemplateCard);
  sync($("#artworks-grid"), state.artworks, buildArtworkCard, updateArtworkCard);
  sync($("#batches-list"), state.batches, buildBatch, updateBatch);
  $("#templates-empty").hidden = state.templates.length > 0;
  $("#artworks-empty").hidden = state.artworks.length > 0;
  $("#batches-empty").hidden = state.batches.length > 0;
  updateRenderForm();
}

let refreshing = null;
let timer = null;

function refresh() {
  refreshing ??= (async () => {
    try {
      const [templates, artworks, batches] = await Promise.all([
        api("GET", "/templates"), api("GET", "/artworks"), api("GET", "/batches")]);
      Object.assign(state, { templates, artworks, batches });
      await fetchFiles(batches);
      render();
    } catch (err) {
      toast(`Can't reach the server: ${err.message}`, true);
    } finally {
      refreshing = null;
      schedule();
    }
  })();
  return refreshing;
}

function schedule() {
  clearTimeout(timer);
  const busy = state.templates.some((t) => t.status === "preparing")
    || state.batches.some((b) => b.status === "queued" || b.status === "running");
  // Poll quickly while work is in flight, slowly otherwise in case another tab changed things.
  timer = setTimeout(refresh, busy ? POLL_MS : 15000);
}

// Start

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".dropzone").forEach(setUpDropzone);
  // Dropping a file anywhere else would navigate away from the app.
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", (e) => e.preventDefault());

  document.querySelectorAll("[data-select-all]").forEach((b) =>
    b.addEventListener("click", () => selectAll(b.dataset.selectAll, true)));
  document.querySelectorAll("[data-select-none]").forEach((b) =>
    b.addEventListener("click", () => selectAll(b.dataset.selectNone, false)));

  const margin = $("#margin");
  margin.addEventListener("input", () => { $("#margin-value").textContent = `${margin.value}%`; });
  $("#render-button").addEventListener("click", startBatch);

  viewer.el = $("#viewer");
  $("#viewer-close").addEventListener("click", () => viewer.el.close());
  viewer.el.addEventListener("click", (e) => { if (e.target === viewer.el) viewer.el.close(); });
  viewer.el.querySelector(".prev").addEventListener("click", () => step(-1));
  viewer.el.querySelector(".next").addEventListener("click", () => step(1));
  $("#viewer-outline input").addEventListener("change", drawViewer);
  document.addEventListener("keydown", (e) => {
    if (!viewer.el.open) return;
    if (e.key === "ArrowLeft") step(-1);
    if (e.key === "ArrowRight") step(1);
  });

  refresh();
});
