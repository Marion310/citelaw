const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

const STORAGE_KEY = "citelaw.projects.v1";
const CURRENT_PROJECT_KEY = "citelaw.currentProject.v1";
const routeNames = { research: "Research", files: "My files", documents: "Documents", library: "Library", projects: "Projects", citations: "Citation check" };

const state = {
  route: "research",
  filter: "all",
  mode: "fast",
  resultFilter: "all",
  results: null,
  landmarks: [],
  landmarkMap: new Map(),
  sources: [],
  volume: null,
  volumeShown: 60,
  volumeFilter: "",
  projects: loadProjects(),
  currentProjectId: localStorage.getItem(CURRENT_PROJECT_KEY),
  openItem: null,
  citationResults: null,
  lastFocus: null,
  aiConfigured: false,
  aiModel: null,
  uscodeTitles: [],
  uscodeLoaded: false,
  stateDirectory: [],
  stateDirectoryLoaded: false,
  reporters: [],
  reportersLoaded: false,
  reporterVolume: null,
  reporterVolumeShown: 60,
  reporterVolumeFilter: "",
  attachments: [],
  files: [],
  documents: [],
  chatHistory: [],
  currentDocument: null,
  profile: loadProfile(),
  authMode: "signup",
};

function uid() {
  return globalThis.crypto?.randomUUID?.() || `p-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function loadProjects() {
  try {
    const value = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
    if (Array.isArray(value)) return value;
  } catch (_) {}
  return [{
    id: uid(),
    name: "My research",
    description: "Saved authorities and notes",
    items: [],
    notes: [],
    createdAt: new Date().toISOString(),
    updatedAt: new Date().toISOString(),
  }];
}

function persistProjects() {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(state.projects));
  if (state.currentProjectId) localStorage.setItem(CURRENT_PROJECT_KEY, state.currentProjectId);
  updateProjectCount();
}

function currentProject() {
  return state.projects.find(project => project.id === state.currentProjectId) || state.projects[0] || null;
}

function ensureProject() {
  let project = currentProject();
  if (!project) {
    project = {
      id: uid(), name: "My research", description: "Saved authorities and notes",
      items: [], notes: [], createdAt: new Date().toISOString(), updatedAt: new Date().toISOString(),
    };
    state.projects.unshift(project);
    state.currentProjectId = project.id;
    persistProjects();
  }
  return project;
}

function updateProjectCount() {
  const el = $("#project-count");
  if (el) el.textContent = state.projects.length;
}

function escapeHTML(value) {
  return String(value ?? "").replace(/[&<>'"]/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" }[char]));
}

function safeUrl(value) {
  if (!value) return "#";
  try {
    const url = new URL(value, window.location.origin);
    return ["https:", "http:"].includes(url.protocol) ? url.href : "#";
  } catch (_) {
    return "#";
  }
}

function truncate(value, length = 260) {
  const text = String(value || "").replace(/\s+/g, " ").trim();
  return text.length > length ? `${text.slice(0, length).trim()}…` : text;
}

function formatNumber(value) {
  const number = Number(value || 0);
  if (number >= 10000) return `${Math.floor(number / 1000)}k+`;
  return new Intl.NumberFormat("en-US").format(number);
}

function formatDate(value) {
  if (!value) return "Date unavailable";
  if (/^\d{4}$/.test(value)) return value;
  if (/^\d{4}-\d{2}$/.test(value)) return value.slice(0, 4);
  const date = new Date(`${value}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
}

function formatDateTime(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

function itemKey(item) {
  return item?.path || item?.id || item?.source_url || `${item?.title}-${item?.citation}`;
}

function isSaved(item) {
  const project = currentProject();
  const key = itemKey(item);
  return Boolean(project?.items?.some(saved => itemKey(saved) === key));
}

function allResultItems() {
  if (!state.results) return [];
  return [
    ...(state.results.cases || []),
    ...(state.results.statutes || []),
    ...(state.results.state_law || []),
    ...(state.results.regulations || []),
    ...(state.results.register || []),
    ...(state.results.secondary || []),
    ...(state.results.rules || []),
    ...(state.results.dockets || []),
  ];
}

function findResultItem(key) {
  return allResultItems().find(item => itemKey(item) === key);
}

function icon(name, className = "") {
  return `<svg class="icon ${className}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
}

function toast(message, type = "success") {
  const region = $("#toast-region");
  const node = document.createElement("div");
  node.className = `toast ${type === "error" ? "error" : ""}`;
  node.innerHTML = `${icon(type === "error" ? "info" : "check")}<span></span>`;
  $("span", node).textContent = message;
  region.appendChild(node);
  setTimeout(() => {
    node.style.opacity = "0";
    node.style.transform = "translateY(5px)";
    setTimeout(() => node.remove(), 220);
  }, 3600);
}

async function api(path, options = {}) {
  const isForm = options.body instanceof FormData;
  const response = await fetch(path, {
    ...options,
    headers: { ...(isForm ? {} : { "Content-Type": "application/json" }), ...(options.headers || {}) },
  });
  let data;
  try { data = await response.json(); } catch (_) { data = null; }
  if (!response.ok) {
    const message = data?.detail || `Request failed (${response.status})`;
    throw new Error(typeof message === "string" ? message : "Request failed");
  }
  return data;
}

/* Routing */
function handleRoute() {
  let route = location.hash.replace(/^#/, "").split("?")[0] || "research";
  if (!routeNames[route]) route = "research";
  state.route = route;
  $$(".page").forEach(page => { page.hidden = page.id !== `page-${route}`; });
  $$(".nav-item").forEach(item => item.classList.toggle("active", item.dataset.route === route));
  $("#page-title").textContent = routeNames[route];
  document.title = route === "research" ? "Citelaw — Legal AI for Research, Drafting & Citations" : `${routeNames[route]} — Citelaw`;
  closeSidebar();
  document.body.classList.toggle("inner-page", route !== "research");
  if (route === "projects") renderProjects();
  if (route === "files") loadFiles();
  if (route === "documents") {
    loadFiles();
    loadDocuments();
  }
  if (route === "library") {
    renderSources();
    renderLibraryLandmarks();
    renderStateDirectory();
    renderUscodeTitles();
    renderReporters();
    loadUscodeTitles();
    loadStateDirectory();
    loadReporters();
  }
  window.scrollTo({ top: 0, behavior: "instant" });
}

function openSidebar() {
  $("#sidebar").classList.add("open");
  $(".sidebar-scrim").classList.add("open");
}
function closeSidebar() {
  $("#sidebar")?.classList.remove("open");
  $(".sidebar-scrim")?.classList.remove("open");
}

/* Profile */
function loadProfile() {
  try { return JSON.parse(localStorage.getItem("citelaw.profile.v1") || "null"); } catch (_) { return null; }
}
async function fetchProfile() {
  try {
    const data = await api("/api/auth/me");
    state.profile = data.user || null;
    if (state.profile) localStorage.setItem("citelaw.profile.v1", JSON.stringify(state.profile));
    else localStorage.removeItem("citelaw.profile.v1");
    renderProfile();
  } catch (_) {}
}
function renderProfile() {
  const target = $("#auth-actions");
  if (!target) return;
  if (state.profile?.name) {
    const initial = state.profile.name.trim().slice(0, 2).toUpperCase();
    target.innerHTML = `<button class="avatar-button" data-action="profile-menu" aria-label="Account menu"><span class="avatar">${escapeHTML(initial)}</span>${state.profile.role === "admin" ? `<span class="admin-chip">Admin</span>` : ""}</button>`;
  } else {
    target.innerHTML = `<button class="button auth-login" data-action="open-auth" data-auth-mode="login">Login</button><button class="button primary auth-signup" data-action="open-auth" data-auth-mode="signup">Sign Up</button>`;
  }
}
function openAuth(mode = "signup") {
  const modal = $("#auth-modal");
  modal.classList.add("open");
  modal.setAttribute("aria-hidden", "false");
  setAuthMode(mode);
  setTimeout(() => (mode === "signup" ? $("#auth-name") : $("#auth-email")).focus(), 80);
}
function closeAuth() {
  $("#auth-modal").classList.remove("open");
  $("#auth-modal").setAttribute("aria-hidden", "true");
}
function setAuthMode(mode) {
  state.authMode = mode;
  $$(".auth-tabs button").forEach(button => button.classList.toggle("active", button.dataset.authMode === mode));
  $("#auth-name-label").hidden = mode !== "signup";
  $("#auth-name").hidden = mode !== "signup";
  $("#auth-name").required = mode === "signup";
  $("#auth-submit").textContent = mode === "signup" ? "Create account" : "Sign in";
  $("#auth-modal").querySelector("h2").textContent = mode === "signup" ? "Save your research" : "Welcome back";
}
async function saveProfile(event) {
  event.preventDefault();
  const mode = state.authMode;
  const button = $("#auth-submit");
  button.disabled = true;
  try {
    const result = await api(`/api/auth/${mode === "signup" ? "register" : "login"}`, {
      method: "POST",
      body: JSON.stringify({
        name: $("#auth-name").value.trim(),
        email: $("#auth-email").value.trim(),
        password: $("#auth-password").value,
      }),
    });
    state.profile = result.user;
    localStorage.setItem("citelaw.profile.v1", JSON.stringify(state.profile));
    renderProfile();
    closeAuth();
    toast(`Signed in as ${state.profile.name}.`);
  } catch (error) { toast(error.message, "error"); }
  finally { button.disabled = false; }
}
function profileMenu() {
  if (!state.profile) return;
  const menu = $("#account-menu");
  const willOpen = menu.hidden;
  menu.hidden = !willOpen;
  if (!willOpen) return;
  menu.innerHTML = `<div class="account-id"><span class="avatar">${escapeHTML(state.profile.name.slice(0, 2).toUpperCase())}</span><div><strong>${escapeHTML(state.profile.name)}</strong><span>${escapeHTML(state.profile.email)}</span></div></div><div class="account-role">${state.profile.role === "admin" ? "Administrator · all features" : "Workspace member"}</div><button class="account-action" data-action="sign-out">${icon("arrow-right")} Sign out</button>`;
}
async function signOut() {
  try { await api("/api/auth/logout", { method: "POST", body: "{}" }); } catch (_) {}
  state.profile = null;
  localStorage.removeItem("citelaw.profile.v1");
  $("#account-menu").hidden = true;
  renderProfile();
  toast("Signed out.");
}

/* Popovers and modes */
function closePopovers(exceptId = null) {
  for (const id of ["project-menu", "prompt-menu", "mode-menu", "jurisdiction-menu", "files-menu", "account-menu"]) {
    const node = $(`#${id}`);
    if (node && id !== exceptId) node.hidden = true;
  }
  $$(".meta-trigger, .prompt-tool").forEach(button => button.setAttribute("aria-expanded", "false"));
}
function togglePopover(id, trigger) {
  const node = $(`#${id}`);
  if (!node) return;
  const willOpen = node.hidden;
  closePopovers(willOpen ? id : null);
  node.hidden = !willOpen;
  trigger?.setAttribute("aria-expanded", String(willOpen));
}
function setMode(mode) {
  const names = { fast: "Fast", deep: "Deep", sonnet: "Sonnet", haiku: "Haiku", gemini: "Gemini", opus: "Opus", luna: "Luna", search: "Search" };
  state.mode = mode;
  $("#mode-label").textContent = names[mode] || "Fast";
  $$("#mode-menu button").forEach(button => button.classList.toggle("selected", button.dataset.mode === mode));
  closePopovers();
}
function setJurisdiction(filter, label) {
  state.filter = filter;
  $("#jurisdiction-label").textContent = label;
  $$("#jurisdiction-menu button").forEach(button => button.classList.toggle("selected", button.dataset.filter === filter));
  closePopovers();
}
function renderProjectMenu() {
  const target = $("#project-menu-list");
  if (!target) return;
  target.innerHTML = state.projects.map(project => `<button class="project-menu-item" data-action="choose-project" data-id="${project.id}"><span>${escapeHTML(project.name)}</span>${project.id === currentProject()?.id ? icon("check") : ""}</button>`).join("");
  $("#project-trigger-label").textContent = "Project";
}
function chooseProject(id) {
  state.currentProjectId = id;
  localStorage.setItem(CURRENT_PROJECT_KEY, id);
  renderProjectMenu();
  closePopovers();
  toast("Project selected.");
}

/* Files */
async function loadFiles() {
  try {
    const data = await api("/api/files");
    state.files = data.files || [];
    renderFiles();
    renderDraftFiles();
  } catch (error) {
    if (state.route === "files") toast(error.message, "error");
  }
}
function formatBytes(size) {
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / 1024 / 1024).toFixed(1)} MB`;
}
function renderFiles() {
  const target = $("#file-grid");
  if (!target) return;
  target.innerHTML = state.files.length ? state.files.map(file => `<article class="file-card">
    <span class="file-icon">${icon("file")}</span>
    <div class="file-main"><h3>${escapeHTML(file.name)}</h3><p>${escapeHTML(formatBytes(file.size))} · ${file.chars ? `${formatNumber(file.chars)} characters extracted` : "No text layer"}</p></div>
    <div class="file-actions"><a class="icon-action" href="/api/files/${file.id}/raw" target="_blank" rel="noopener" aria-label="Open file">${icon("arrow-up-right")}</a><button class="icon-action danger" data-action="delete-file" data-id="${file.id}" aria-label="Delete file">${icon("trash")}</button></div>
  </article>`).join("") : `<div class="empty-results" style="grid-column:1/-1"><div class="empty-icon">${icon("file")}</div><h3>No files yet</h3><p>Upload a document to start reading it with Citelaw.</p></div>`;
}
function renderDraftFiles() {
  const select = $("#draft-files");
  if (!select) return;
  select.innerHTML = state.files.filter(file => file.chars).map(file => `<option value="${file.id}">${escapeHTML(file.name)}</option>`).join("") || `<option disabled>No extracted files available</option>`;
}
async function uploadFiles(list) {
  const files = [...list].filter(Boolean);
  if (!files.length) return;
  const form = new FormData();
  files.forEach(file => form.append("files", file));
  toast(`Uploading ${files.length} file${files.length === 1 ? "" : "s"}…`);
  try {
    const data = await api("/api/files", { method: "POST", body: form });
    state.files = [...(data.files || []), ...state.files];
    state.attachments = [...(data.files || []).map(file => ({ id: file.id, name: file.name })), ...state.attachments];
    renderFiles();
    renderDraftFiles();
    renderFileChips();
    toast(`${files.length} file${files.length === 1 ? "" : "s"} ready.`);
  } catch (error) { toast(error.message, "error"); }
}
function renderFileChips() {
  const wrap = $("#file-chips");
  if (!wrap) return;
  wrap.hidden = !state.attachments.length;
  wrap.innerHTML = state.attachments.map(file => `<span class="file-chip">${icon("file")} ${escapeHTML(file.name)} <button data-action="remove-attachment" data-id="${file.id}" aria-label="Remove attachment">${icon("x")}</button></span>`).join("");
  const fileList = $("#file-list");
  if (fileList) fileList.innerHTML = state.attachments.length ? state.attachments.map(file => `<p class="popover-empty">${escapeHTML(file.name)}</p>`).join("") : `<p class="popover-empty">No files attached.</p>`;
}
async function deleteFile(id) {
  try {
    await api(`/api/files/${id}`, { method: "DELETE" });
    state.files = state.files.filter(file => file.id !== id);
    state.attachments = state.attachments.filter(file => file.id !== id);
    renderFiles();
    renderDraftFiles();
    renderFileChips();
    toast("File deleted.");
  } catch (error) { toast(error.message, "error"); }
}

/* Chat */
function startChat() {
  $("#research-home").hidden = true;
  $("#search-results").hidden = true;
  $("#chat-view").hidden = false;
  $("#chat-messages").innerHTML = "";
  state.chatHistory = [];
  state.attachments = [];
  renderFileChips();
  window.scrollTo({ top: 0, behavior: "instant" });
}
function chatUserBubble(question, files = []) {
  const node = document.createElement("div");
  node.className = "message-user";
  node.innerHTML = `<div>${escapeHTML(question)}</div>${files.length ? `<div class="attachment-note">${files.map(file => `<span>${escapeHTML(file.name)}</span>`).join("")}</div>` : ""}`;
  $("#chat-messages").appendChild(node);
}
function answerSources(sources) {
  if (!sources?.length) return "";
  return `<div class="answer-sources"><h3>Sources relied on</h3>${sources.map((source, index) => `<div class="answer-source"><span class="source-num">${index + 1}</span><div class="source-copy">${source.url ? `<a href="${safeUrl(source.url)}" target="_blank" rel="noopener">${escapeHTML(source.title || source.citation || "Source")}</a>` : `<strong>${escapeHTML(source.title || source.citation || "Source")}</strong>`}<span>${escapeHTML(source.kind || "")}${source.citation ? ` · ${escapeHTML(source.citation)}` : ""}</span></div><div class="source-actions"><button data-action="save-ask-source" data-index="${index}" title="Save to project">${icon("bookmark")}</button></div></div>`).join("")}</div>`;
}
async function askQuestion(question, options = {}) {
  const clean = String(question || "").trim();
  if (clean.length < 2) { toast("Enter a question first.", "error"); return; }
  const history = state.chatHistory.slice(-8);
  const attachments = [...state.attachments];
  if (!options.followup) startChat();
  chatUserBubble(clean, attachments);
  state.attachments = [];
  renderFileChips();
  if (options.followup) $("#followup-input").value = "";
  else $("#ask-input").value = "";
  const loading = document.createElement("div");
  loading.className = "message-assistant";
  loading.innerHTML = `<div class="chat-loading"><span class="spinner"></span> Reading public sources${attachments.length ? " and your files" : ""}…</div>`;
  $("#chat-messages").appendChild(loading);
  loading.scrollIntoView({ block: "end", behavior: "smooth" });
  try {
    const result = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({
        question: clean,
        source: state.filter,
        mode: state.mode === "search" ? "fast" : state.mode,
        attachment_ids: attachments.map(file => file.id),
        history,
        jurisdiction: $("#jurisdiction-label").textContent || "United States",
      }),
    });
    let body = result.html || `<p>${escapeHTML(result.answer)}</p>`;
    body = body.replace(/<sup class="cite-ref">(\d+)<\/sup>/g, (match, number) => {
      const source = result.sources?.[Number(number) - 1];
      return source?.url ? `<a class="cite-ref" href="${safeUrl(source.url)}" target="_blank" rel="noopener">${number}</a>` : `<span class="cite-ref">${number}</span>`;
    });
    loading.innerHTML = `<div class="answer-head"><svg class="brand-glyph"><use href="#i-open-book"/></svg><span>${escapeHTML(result.model_name || "Citelaw")} · ${escapeHTML(result.mode || state.mode)}</span></div><div class="answer-body">${body}</div>${answerSources(result.sources)}<div class="answer-tools"><button class="button secondary small" data-action="copy-answer">${icon("copy")} Copy</button><button class="button secondary small" data-action="search-answer">${icon("search")} Search sources</button><button class="button ghost small" data-action="new-chat">${icon("plus")} New question</button></div><div class="digest-footer">${icon("info")} AI output can contain errors. Open and verify every cited authority.</div>`;
    state.chatHistory.push({ role: "user", content: clean }, { role: "assistant", content: result.answer });
    state.askSources = result.sources || [];
    loading.dataset.answer = result.answer;
    if (result.warning) toast(result.warning, "error");
  } catch (error) {
    loading.innerHTML = `<div class="empty-results"><h3>The answer could not be generated</h3><p>${escapeHTML(error.message)}</p><button class="button secondary" data-action="retry-answer" data-question="${escapeHTML(clean)}">Try again</button></div>`;
  }
}

/* Documents */
async function loadDocuments() {
  try {
    const data = await api("/api/documents");
    state.documents = data.documents || [];
    renderDocuments();
  } catch (error) { if (state.route === "documents") toast(error.message, "error"); }
}
function renderDocuments() {
  const target = $("#document-list");
  if (!target) return;
  target.innerHTML = `<h2>Saved drafts</h2>` + (state.documents.length ? state.documents.map(doc => `<article class="document-item"><div class="document-item-copy"><h3>${escapeHTML(doc.title)}</h3><p>${escapeHTML(doc.document_type)} · ${escapeHTML(doc.jurisdiction)} · ${formatDateTime(doc.created_at)} · <span class="document-status">${escapeHTML(doc.status || "draft")}</span></p></div><div class="file-actions"><button class="icon-action" data-action="open-document" data-id="${doc.id}" aria-label="Open draft">${icon("note")}</button><button class="icon-action danger" data-action="delete-document" data-id="${doc.id}" aria-label="Delete draft">${icon("trash")}</button></div></article>`).join("") : `<div class="empty-project"><div class="empty-icon">${icon("note")}</div><h3>No drafts yet</h3><p>Complete the form to create your first document.</p></div>`);
}
async function draftDocument(event) {
  event.preventDefault();
  const button = $("#draft-submit");
  button.disabled = true;
  button.innerHTML = `<span class="spinner"></span> Drafting…`;
  try {
    const selected = [...$("#draft-files").selectedOptions].map(option => option.value).filter(Boolean);
    const result = await api("/api/documents/draft", {
      method: "POST",
      body: JSON.stringify({
        document_type: $("#draft-type").value,
        title: $("#draft-title").value,
        facts: $("#draft-facts").value,
        instructions: $("#draft-instructions").value,
        jurisdiction: $("#draft-jurisdiction").value,
        model: $("#draft-model").value,
        attachment_ids: selected,
      }),
    });
    state.currentDocument = result.document;
    state.documents.unshift(result.document);
    showDocument(result.document, result.content, result.document.html || null);
    renderDocuments();
    toast("Draft created.");
  } catch (error) { toast(error.message, "error"); }
  finally { button.disabled = false; button.innerHTML = `${icon("spark")} Draft document`; }
}
function showDocument(doc, content, html) {
  const viewer = $("#document-viewer");
  $("#document-viewer-wrap").hidden = false;
  $("#document-list").hidden = true;
  viewer.innerHTML = `<h1>${escapeHTML(doc.title)}</h1><div class="doc-meta">${escapeHTML(doc.document_type)} · ${escapeHTML(doc.jurisdiction)} · ${formatDateTime(doc.created_at)} · ${escapeHTML(doc.model_name || "Citelaw")}</div><div>${html || escapeHTML(content || "").split(/\n{2,}/).map(block => `<p>${block.replace(/\n/g, "<br>")}</p>`).join("")}</div>`;
  $("#doc-docx").href = `/api/documents/${doc.id}.docx`;
  $("#doc-pdf").href = `/api/documents/${doc.id}.pdf`;
  viewer.dataset.content = content || "";
  $("#document-viewer-wrap").scrollIntoView({ behavior: "smooth", block: "start" });
}
async function openDocument(id) {
  try {
    const data = await api(`/api/documents/item/${id}`);
    state.currentDocument = data.document;
    showDocument(data.document, data.content, data.html);
  } catch (error) { toast(error.message, "error"); }
}
function closeDocumentView() {
  $("#document-viewer-wrap").hidden = true;
  $("#document-list").hidden = false;
}
async function deleteDocument(id) {
  try {
    await api(`/api/documents/${id}`, { method: "DELETE" });
    state.documents = state.documents.filter(doc => doc.id !== id);
    renderDocuments();
    toast("Draft deleted.");
  } catch (error) { toast(error.message, "error"); }
}

/* Landmark library */
async function loadLandmarks() {
  if (state.landmarks.length) return;
  try {
    const data = await api("/api/cases/landmark");
    state.landmarks = data.cases || [];
    state.landmarkMap = new Map(state.landmarks.map(item => [item.id, item]));
    renderHomeLandmarks();
    if (state.route === "library") renderLibraryLandmarks();
  } catch (error) {
    const target = $("#home-landmarks");
    if (target) target.innerHTML = `<div class="empty-results" style="grid-column:1/-1"><h3>Could not load the case library</h3><p>${escapeHTML(error.message)}</p><button class="button secondary" data-action="retry-landmarks">Try again</button></div>`;
  }
}

function landmarkCard(item) {
  const topic = (item.topics || []).slice(0, 2).join(" · ");
  return `<button class="landmark-card" data-action="open-landmark" data-id="${escapeHTML(item.id)}">
    <div class="landmark-top"><span class="case-type-badge">${icon("scale")} Supreme Court</span><span class="landmark-year">${escapeHTML(item.year || "")}</span></div>
    <h3>${escapeHTML(item.name)}</h3>
    <div class="landmark-citation">${escapeHTML(item.citation)}</div>
    <p class="landmark-holding">${escapeHTML(item.holding || "Open the opinion to read the Court’s reasoning.")}</p>
    <div class="landmark-footer"><span class="landmark-topic">${escapeHTML(topic)}</span><span class="round-arrow">${icon("arrow-up-right")}</span></div>
  </button>`;
}

function renderHomeLandmarks() {
  const target = $("#home-landmarks");
  if (!target) return;
  target.innerHTML = state.landmarks.slice(0, 6).map(landmarkCard).join("") || `<div class="loading-block" style="grid-column:1/-1"><div class="spinner"></div>Loading authorities…</div>`;
}

function renderLibraryLandmarks() {
  const target = $("#library-landmarks");
  if (!target || !state.landmarks.length) return;
  target.innerHTML = state.landmarks.map(landmarkCard).join("");
}

function openLandmark(id) {
  const item = state.landmarkMap.get(id);
  if (!item) return;
  if (item.path) {
    openCase(item.path);
  } else {
    state.openItem = {
      id: item.id,
      type: "case",
      title: item.name,
      citation: item.citation,
      decision_date: item.decision_date,
      court: item.court,
      source: item.source || "Supreme Court of the United States",
      source_url: item.source_url,
      snippet: item.holding,
      topics: item.topics,
    };
    renderExternalDocument(state.openItem, item.holding);
    openModal("#document-modal");
  }
}

/* Sources and volume browsing */
async function loadSources() {
  if (state.sources.length) return;
  try {
    const data = await api("/api/sources");
    state.sources = data.sources || [];
    if (state.route === "library") renderSources();
  } catch (_) {}
}

function sourceIcon(id) {
  return ({
    uscode: "book",
    cap: "scale",
    ecfr: "book",
    "federal-register": "globe",
    scotus: "shield",
    openlegalcodes: "book",
    "state-law": "book",
    "state-courts": "scale",
    "court-forms": "file",
    recap: "folder",
    "citation-network": "database",
    secondary: "note",
  })[id] || "database";
}

async function loadUscodeTitles() {
  if (state.uscodeLoaded) return;
  try {
    const data = await api("/api/uscode/titles");
    state.uscodeTitles = data.titles || [];
    state.uscodeLoaded = true;
    renderUscodeTitles();
  } catch (_) {}
}

function renderUscodeTitles() {
  const target = $("#uscode-title-list");
  if (!target || !state.uscodeTitles.length) return;
  const total = state.uscodeTitles.reduce((sum, item) => sum + (item.section_count || 0), 0);
  target.innerHTML = `<div class="uscode-title-summary"><strong>${state.uscodeTitles.length} U.S. Code titles</strong><span>${formatNumber(total)} sections · current public-law release</span></div>
    <div class="uscode-title-chips">${state.uscodeTitles.map(item => `<button data-action="uscode-title" data-title="${escapeHTML(item.title)}" title="${escapeHTML(item.heading)}">${escapeHTML(item.title)}</button>`).join("")}</div>`;
}

async function loadStateDirectory() {
  if (state.stateDirectoryLoaded) return;
  try {
    const data = await api("/api/states/directory");
    state.stateDirectory = data.states || [];
    state.stateDirectoryLoaded = true;
    renderStateDirectory();
  } catch (_) {}
}

function renderStateDirectory() {
  const target = $("#state-directory");
  if (!target || !state.stateDirectory.length) return;
  target.innerHTML = state.stateDirectory.map(item => {
    const links = [
      item.statutes_url ? `<a href="${safeUrl(item.statutes_url)}" target="_blank" rel="noopener">Statutes</a>` : "",
      item.court_rules_url ? `<a href="${safeUrl(item.court_rules_url)}" target="_blank" rel="noopener">Court rules</a>` : "",
      item.regulations_url ? `<a href="${safeUrl(item.regulations_url)}" target="_blank" rel="noopener">Regulations</a>` : "",
      item.legislature_url ? `<a href="${safeUrl(item.legislature_url)}" target="_blank" rel="noopener">Legislature</a>` : "",
    ].filter(Boolean).join("");
    return `<article class="state-card"><span class="state-code">${escapeHTML(item.code)}</span><div><h4>${escapeHTML(item.name)}</h4><p>${links}</p></div></article>`;
  }).join("");
}

async function loadReporters() {
  if (state.reportersLoaded) return;
  try {
    const data = await api("/api/reporters");
    state.reporters = data.reporters || [];
    state.reportersLoaded = true;
    renderReporters();
  } catch (_) {}
}

function reporterGroup(reporter) {
  const juris = (reporter.jurisdictions || []).map(item => item.name_long || item.name).filter(Boolean);
  if (juris.includes("Regional")) return "Regional reporters";
  if (juris.length && juris.every(name => name === "United States")) return "Federal reporters";
  const state = juris.find(name => name !== "United States" && name !== "Regional");
  return state ? `${state} reporters` : "Other reporters";
}

function renderReporters() {
  const select = $("#reporter-select");
  if (!select || !state.reporters.length) return;
  if (select.options.length > 0) return;
  const groups = new Map();
  for (const reporter of state.reporters) {
    const group = reporterGroup(reporter);
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(reporter);
  }
  let html = "";
  for (const group of [...groups.keys()].sort()) {
    const items = groups.get(group).sort((a, b) => (a.short_name || a.slug).localeCompare(b.short_name || b.slug));
    html += `<optgroup label="${escapeHTML(group)}">`;
    for (const reporter of items) {
      html += `<option value="${escapeHTML(reporter.slug)}">${escapeHTML(reporter.short_name || reporter.slug)} — ${escapeHTML(reporter.name)}</option>`;
    }
    html += "</optgroup>";
  }
  select.innerHTML = html;
  const cal = state.reporters.find(reporter => reporter.slug === "cal");
  if (cal) select.value = "cal";
  populateReporterVolumes();
}

function populateReporterVolumes() {
  const reporterSelect = $("#reporter-select");
  const volumeSelect = $("#reporter-volume-select");
  if (!reporterSelect || !volumeSelect) return;
  const reporter = state.reporters.find(item => item.slug === reporterSelect.value);
  if (!reporter) { volumeSelect.innerHTML = ""; return; }
  const volumes = [...(reporter.volumes || [])].sort((a, b) => {
    const na = Number(a), nb = Number(b);
    return Number.isFinite(na) && Number.isFinite(nb) ? na - nb : String(a).localeCompare(String(b));
  });
  volumeSelect.innerHTML = volumes.map(volume => `<option value="${escapeHTML(volume)}">Volume ${escapeHTML(volume)}</option>`).join("");
}

async function loadReporterVolume(slug, volume) {
  const target = $("#reporter-volume-results");
  if (!target) return;
  target.innerHTML = `<div class="loading-block"><div class="spinner"></div>Loading reporter volume…</div>`;
  try {
    const data = await api(`/api/reporters/${encodeURIComponent(slug)}/volume/${encodeURIComponent(volume)}`);
    state.reporterVolume = data;
    state.reporterVolumeShown = 60;
    state.reporterVolumeFilter = "";
    renderReporterVolumeResults();
  } catch (error) {
    target.innerHTML = `<div class="empty-results"><h3>Volume unavailable</h3><p>${escapeHTML(error.message)}</p></div>`;
  }
}

function reporterVolumeCases() {
  const cases = state.reporterVolume?.cases || [];
  const query = state.reporterVolumeFilter.trim().toLowerCase();
  if (!query) return cases;
  return cases.filter(item => `${item.title} ${item.citation} ${item.decision_date}`.toLowerCase().includes(query));
}

function renderReporterVolumeResults() {
  const target = $("#reporter-volume-results");
  if (!target || !state.reporterVolume) return;
  const data = state.reporterVolume;
  target.innerHTML = `<div class="volume-summary">
    <div><strong>${escapeHTML(data.short_name || data.reporter)} · Volume ${escapeHTML(data.volume)}</strong><br><span id="reporter-volume-count">${formatNumber(data.count)} opinions</span></div>
    <input class="volume-filter" id="reporter-volume-filter" type="search" placeholder="Filter this volume…" aria-label="Filter reporter volume cases">
  </div><div class="volume-list" id="reporter-volume-list"></div>`;
  renderReporterVolumeRows();
}

function renderReporterVolumeRows() {
  const list = $("#reporter-volume-list");
  if (!list || !state.reporterVolume) return;
  const filtered = reporterVolumeCases();
  const count = $("#reporter-volume-count");
  if (count) count.textContent = `${formatNumber(filtered.length)} of ${formatNumber(state.reporterVolume.count)} opinions`;
  const visible = filtered.slice(0, state.reporterVolumeShown);
  list.innerHTML = visible.map(item => `<div class="volume-row">
    <div class="volume-row-main"><h4>${escapeHTML(item.title)}</h4><p>${escapeHTML(item.citation)} · ${escapeHTML(formatDate(item.decision_date))}</p></div>
    <button class="button secondary small" data-action="open-case" data-path="${escapeHTML(item.path)}">Read opinion</button>
  </div>`).join("") || `<div class="loading-block">No opinions match this filter.</div>`;
  if (filtered.length > visible.length) {
    list.insertAdjacentHTML("beforeend", `<button class="volume-more" data-action="load-more-reporter">Show more · ${formatNumber(filtered.length - visible.length)} remaining</button>`);
  }
}

function renderSources() {
  const target = $("#source-grid");
  if (!target) return;
  if (!state.sources.length) {
    target.innerHTML = `<div class="loading-block" style="grid-column:1/-1"><div class="spinner"></div>Connecting to public sources…</div>`;
    loadSources();
    return;
  }
  target.innerHTML = state.sources.map(source => `<article class="source-card">
    <div class="source-card-top"><span class="source-logo">${icon(sourceIcon(source.id))}</span><span class="source-connected"><span class="status-dot"></span> Available</span></div>
    <h3>${escapeHTML(source.name)}</h3>
    <div class="source-provider">${escapeHTML(source.provider)}</div>
    <p class="source-coverage">${escapeHTML(source.coverage)}</p>
    <div class="source-card-footer"><span class="source-license">${escapeHTML(source.license)}</span><a href="${safeUrl(source.url)}" target="_blank" rel="noopener">Visit source ${icon("arrow-up-right")}</a></div>
  </article>`).join("");
}

async function loadVolume(volume) {
  const target = $("#volume-results");
  target.innerHTML = `<div class="loading-block"><div class="spinner"></div>Loading U.S. Reports volume ${escapeHTML(volume)}…</div>`;
  try {
    const data = await api(`/api/cases/volume/${volume}`);
    state.volume = data;
    state.volumeShown = 60;
    state.volumeFilter = "";
    renderVolumeResults();
  } catch (error) {
    target.innerHTML = `<div class="empty-results"><h3>Volume unavailable</h3><p>${escapeHTML(error.message)}</p></div>`;
  }
}

function filteredVolumeCases() {
  const cases = state.volume?.cases || [];
  const query = state.volumeFilter.trim().toLowerCase();
  if (!query) return cases;
  return cases.filter(item => `${item.title} ${item.citation} ${item.decision_date}`.toLowerCase().includes(query));
}

function renderVolumeResults() {
  const target = $("#volume-results");
  if (!state.volume) { target.innerHTML = ""; return; }
  const filtered = filteredVolumeCases();
  target.innerHTML = `<div class="volume-summary">
    <div><strong>Volume ${state.volume.volume} · U.S. Reports</strong><br><span id="volume-count">${formatNumber(filtered.length)} of ${formatNumber(state.volume.count)} opinions</span></div>
    <input class="volume-filter" id="volume-filter" type="search" placeholder="Filter this volume…" aria-label="Filter volume cases">
  </div><div class="volume-list" id="volume-list"></div>`;
  renderVolumeRows();
}

function renderVolumeRows() {
  const list = $("#volume-list");
  if (!list || !state.volume) return;
  const filtered = filteredVolumeCases();
  const count = $("#volume-count");
  if (count) count.textContent = `${formatNumber(filtered.length)} of ${formatNumber(state.volume.count)} opinions`;
  const visible = filtered.slice(0, state.volumeShown);
  list.innerHTML = visible.map(item => `<div class="volume-row">
    <div class="volume-row-main"><h4>${escapeHTML(item.title)}</h4><p>${escapeHTML(item.citation)} · ${escapeHTML(formatDate(item.decision_date))}</p></div>
    <button class="button secondary small" data-action="open-case" data-path="${escapeHTML(item.path)}">Read opinion</button>
  </div>`).join("") || `<div class="loading-block">No opinions match this filter.</div>`;
  if (filtered.length > visible.length) {
    list.insertAdjacentHTML("beforeend", `<button class="volume-more" data-action="load-more-volume">Show more · ${formatNumber(filtered.length - visible.length)} remaining</button>`);
  }
}

/* Search */
async function performSearch(query) {
  const clean = query.trim();
  if (clean.length < 2) { toast("Enter at least two characters to search.", "error"); return; }
  $("#ask-input").value = clean;
  $("#research-home").hidden = true;
  $("#chat-view").hidden = true;
  $("#search-results").hidden = false;
  $("#results-title").textContent = `Results for “${clean}”`;
  $("#results-subtitle").textContent = "Searching connected public sources…";
  $("#results-list").innerHTML = `<div class="loading-block"><div class="spinner"></div>Searching cases, regulations, and federal documents…</div>`;
  $("#digest-panel").innerHTML = `<div class="loading-block"><div class="spinner"></div>Building source digest…</div>`;
  $("#search-results").scrollIntoView({ behavior: "smooth", block: "start" });
  try {
    const params = new URLSearchParams({ q: clean, source: state.filter, page: "1" });
    const data = await api(`/api/search?${params}`);
    state.results = data;
    state.resultFilter = state.filter;
    renderResults();
    if (data.warnings?.length) toast("Some sources did not respond. Available results are shown.", "error");
  } catch (error) {
    state.results = null;
    $("#results-subtitle").textContent = "Search could not be completed";
    $("#results-list").innerHTML = `<div class="empty-results"><div class="empty-icon">${icon("info")}</div><h3>Search unavailable</h3><p>${escapeHTML(error.message)}</p><button class="button secondary" data-action="retry-search">Try again</button></div>`;
    $("#digest-panel").innerHTML = "";
  }
}

function filteredResults() {
  if (!state.results) return [];
  if (state.resultFilter === "cases") return state.results.cases || [];
  if (state.resultFilter === "statutes") return state.results.statutes || [];
  if (state.resultFilter === "state_law") return state.results.state_law || [];
  if (state.resultFilter === "regulations") return state.results.regulations || [];
  if (state.resultFilter === "register") return state.results.register || [];
  if (state.resultFilter === "secondary") return state.results.secondary || [];
  if (state.resultFilter === "rules") return state.results.rules || [];
  if (state.resultFilter === "dockets") return state.results.dockets || [];
  return allResultItems();
}

function renderResults() {
  const data = state.results;
  if (!data) return;
  $("#results-title").textContent = `Results for “${data.query}”`;
  $("#results-subtitle").textContent = `${formatNumber(data.counts.cases)} cases · ${formatNumber(data.counts.statutes)} U.S. Code · ${formatNumber(data.counts.state_law)} state/local · ${formatNumber(data.counts.regulations)} regulations · ${formatNumber(data.counts.register)} Federal Register · ${formatNumber(data.counts.secondary)} secondary · ${formatNumber(data.counts.rules)} rules · ${formatNumber(data.counts.dockets)} dockets`;
  for (const key of ["cases", "statutes", "state_law", "regulations", "register", "secondary", "rules", "dockets"]) {
    const el = $(`#tab-count-${key}`);
    if (el) el.textContent = formatNumber(data.counts[key]);
  }
  $$(".result-tab").forEach(tab => tab.classList.toggle("active", tab.dataset.filter === state.resultFilter));
  const results = filteredResults();
  $("#results-list").innerHTML = results.map(resultCard).join("") || `<div class="empty-results"><div class="empty-icon">${icon("search")}</div><h3>No results in this collection</h3><p>Try another source tab or broaden your search terms.</p><button class="button secondary" data-action="clear-search">Start a new search</button></div>`;
  renderDigest(data.digest);
}

function typeLabel(type) {
  return ({
    case: "Case law",
    statute: "U.S. Code",
    state_statute: "State code",
    regulation: "Regulation",
    register: "Federal Register",
    rule: "Court rule",
    form: "Court form",
    docket: "Docket",
    secondary: "Secondary source",
  })[type] || "Source";
}
function typeIcon(type) {
  return ({
    case: "scale",
    statute: "book",
    state_statute: "book",
    regulation: "book",
    register: "globe",
    rule: "shield",
    form: "file",
    docket: "folder",
    secondary: "note",
  })[type] || "file";
}

function resultCard(item) {
  const key = itemKey(item);
  const saved = isSaved(item);
  let openButton;
  if (item.type === "case" && item.path) {
    openButton = `<button class="button secondary small" data-action="open-case" data-path="${escapeHTML(item.path)}">${icon("book")} Read case</button>`;
  } else if (item.type === "case" && state.landmarkMap.has(item.id)) {
    openButton = `<button class="button secondary small" data-action="open-landmark" data-id="${escapeHTML(item.id)}">${icon("book")} View opinion</button>`;
  } else if (item.type === "statute") {
    openButton = `<button class="button secondary small" data-action="open-statute" data-title="${escapeHTML(item.title_number)}" data-section="${escapeHTML(item.section_number)}">${icon("book")} Read section</button>`;
  } else if (item.type === "rule") {
    openButton = `<button class="button secondary small" data-action="open-rule" data-id="${escapeHTML(item.id)}">${icon("book")} Read rule</button>`;
  } else if (item.source === "Cornell LII state-law directory") {
    openButton = `<button class="button secondary small" data-action="open-state" data-state="${escapeHTML(item.state)}">${icon("book")} State links</button>`;
  } else {
    openButton = `<button class="button secondary small" data-action="open-source" data-key="${escapeHTML(key)}">${icon("file")} View details</button>`;
  }
  return `<article class="result-card">
    <div class="result-meta"><span class="case-type-badge">${icon(typeIcon(item.type))} ${typeLabel(item.type)}</span><span class="result-source">${escapeHTML(item.source || "")}</span><span class="result-date">${escapeHTML(formatDate(item.decision_date))}</span></div>
    <h3>${escapeHTML(item.title)}</h3>
    <div class="result-citation">${escapeHTML(item.citation || "")}</div>
    <p class="result-snippet">${escapeHTML(truncate(item.snippet || item.agency || "Open the source to inspect this authority.", 420))}</p>
    <div class="result-actions">${openButton}<button class="button ghost small ${saved ? "saved" : ""}" data-action="save-item" data-key="${escapeHTML(key)}">${icon("bookmark")} ${saved ? "Saved" : "Save to project"}</button></div>
  </article>`;
}

function renderDigest(digest) {
  const target = $("#digest-panel");
  if (!digest) { target.innerHTML = ""; return; }
  target.innerHTML = `<div class="digest-header">
    <div class="digest-title">${icon("spark")} Source digest <span class="digest-mode">Extractive</span></div>
    <p class="digest-summary">${escapeHTML(digest.summary)}</p>
  </div>
  <div class="digest-points">${(digest.points || []).map(point => `<a class="digest-point" href="${safeUrl(point.url)}" target="_blank" rel="noopener"><span class="digest-kind">${escapeHTML(point.kind)} ${icon("arrow-up-right")}</span><p>${escapeHTML(truncate(point.text, 280))}</p></a>`).join("")}</div>
  ${state.aiConfigured ? `<div class="digest-ai"><button class="button secondary small" data-action="ai-brief">${icon("spark")} Generate AI brief</button><span>Uses ${escapeHTML(state.aiModel || "the configured model")}</span></div>` : ""}
  <div class="digest-footer">${icon("info")} Built from source metadata. Read each authority before relying on it.</div>`;
}

function renderAiAnswer(result) {
  const target = $("#digest-panel");
  const isAI = result.mode === "ai";
  target.innerHTML = `<div class="digest-header">
    <div class="digest-title">${icon("spark")} ${isAI ? "AI research brief" : "Source digest"} <span class="digest-mode">${isAI ? escapeHTML(result.model || "AI") : "Extractive"}</span></div>
    <p class="digest-summary">${isAI ? "Generated only from the retrieved sources below." : "AI was not used for this brief."}</p>
  </div>
  <div class="digest-answer">${String(result.answer || "").split(/\n+/).filter(Boolean).map(paragraph => `<p>${escapeHTML(paragraph)}</p>`).join("")}</div>
  <div class="digest-points">${(result.sources || []).map((source, index) => `<a class="digest-point" href="${safeUrl(source.url)}" target="_blank" rel="noopener"><span class="digest-kind">[${index + 1}] ${escapeHTML(source.kind)} ${icon("arrow-up-right")}</span><p>${escapeHTML(source.title || "")}${source.citation ? ` — ${escapeHTML(source.citation)}` : ""}</p></a>`).join("")}</div>
  <div class="digest-ai"><button class="button ghost small" data-action="source-digest">${icon("arrow-right")} Back to source digest</button></div>
  <div class="digest-footer">${icon("info")} AI output can contain errors. Open and verify every cited authority.</div>`;
}

async function generateAiBrief() {
  if (!state.results) return;
  const button = $('[data-action="ai-brief"]');
  if (button) { button.disabled = true; button.innerHTML = `${icon("clock")} Generating…`; }
  try {
    const result = await api("/api/ask", {
      method: "POST",
      body: JSON.stringify({ question: state.results.query, source: state.results.source || "all" }),
    });
    renderAiAnswer(result);
    if (result.warning) toast(result.warning, "error");
  } catch (error) {
    toast(error.message, "error");
    if (button) { button.disabled = false; button.innerHTML = `${icon("spark")} Generate AI brief`; }
  }
}

function newChat() {
  state.results = null;
  state.chatHistory = [];
  state.attachments = [];
  $("#research-home").hidden = false;
  $("#search-results").hidden = true;
  $("#chat-view").hidden = true;
  $("#ask-input").value = "";
  $("#followup-input").value = "";
  renderFileChips();
  window.scrollTo({ top: 0, behavior: "smooth" });
  setTimeout(() => $("#ask-input").focus(), 60);
}
function clearSearch() { newChat(); }

/* Documents */
function openModal(selector) {
  state.lastFocus = document.activeElement;
  const modal = $(selector);
  modal.classList.add("open");
  modal.setAttribute("aria-hidden", "false");
  document.body.style.overflow = "hidden";
  $(".modal-close", modal)?.focus();
}

function closeModal(selector = "#document-modal") {
  const modal = $(selector);
  if (!modal) return;
  modal.classList.remove("open");
  modal.setAttribute("aria-hidden", "true");
  if (!$(".modal.open")) document.body.style.overflow = "";
  if (state.lastFocus && selector === "#document-modal") state.lastFocus.focus?.();
}

async function openState(code) {
  let entry = state.stateDirectory.find(item => item.code === code);
  if (!entry) {
    try {
      const data = await api("/api/states/directory");
      state.stateDirectory = data.states || [];
      state.stateDirectoryLoaded = true;
      entry = state.stateDirectory.find(item => item.code === code);
    } catch (_) {}
  }
  if (!entry) return;
  const links = [
    ["Official statutes", entry.statutes_url],
    ["Constitution", entry.constitution_url],
    ["Court rules", entry.court_rules_url],
    ["Regulations", entry.regulations_url],
    ["Legislature", entry.legislature_url],
    ["State directory page", entry.source_directory],
  ].filter(([, url]) => url);
  state.openItem = {
    id: `state-${entry.code}`,
    type: "state_statute",
    title: `${entry.name} official legal sources`,
    citation: `${entry.name} (${entry.code})`,
    source: "Cornell LII state-law directory",
    source_url: entry.statutes_url || entry.source_directory,
    snippet: "Official state legal links.",
  };
  $("#document-content").innerHTML = `<header class="document-header">
    <div class="document-badges"><span class="case-type-badge">${icon("book")} State law directory</span></div>
    <h2 id="document-title">${escapeHTML(entry.name)}</h2>
    <div class="document-citation">${escapeHTML(entry.code)} · official state sources</div>
    <div class="document-actions"><button class="button primary small" data-action="save-current">${icon("bookmark")} Save to project</button></div>
  </header>
  <div class="external-document"><div class="empty-icon">${icon("book")}</div><h3>Official links</h3><p>Start with the state’s official code, then check its court rules, regulations, and legislature.</p><div class="state-modal-links">${links.map(([label, url]) => `<a class="button secondary" href="${safeUrl(url)}" target="_blank" rel="noopener">${escapeHTML(label)} ${icon("arrow-up-right")}</a>`).join("")}</div></div>`;
  openModal("#document-modal");
}

async function openRule(ruleId) {
  openModal("#document-modal");
  $("#document-content").innerHTML = `<div class="loading-block" style="padding:80px 20px"><div class="spinner"></div>Loading the court rule…</div>`;
  try {
    const item = await api(`/api/rules/${encodeURIComponent(ruleId)}`);
    state.openItem = {
      id: item.id,
      type: "rule",
      title: item.title,
      citation: item.citation,
      source: item.source,
      source_url: item.source_url,
      snippet: item.snippet,
      release: item.release,
    };
    $("#document-content").innerHTML = `<header class="document-header">
      <div class="document-badges"><span class="case-type-badge">${icon("shield")} Federal Court Rule</span><span class="case-type-badge">${escapeHTML(item.ruleset)}</span></div>
      <h2 id="document-title">${escapeHTML(item.title)}</h2>
      <div class="document-citation">${escapeHTML(item.citation)}</div>
      <div class="document-meta">${escapeHTML(item.source)} · Release ${escapeHTML(item.release || "119-154")}</div>
      <div class="document-actions"><button class="button primary small" data-action="save-current">${icon("bookmark")} Save to project</button><a class="button secondary small" href="${safeUrl(item.source_url)}" target="_blank" rel="noopener">${icon("arrow-up-right")} Official rule</a></div>
    </header>
    <div class="document-body"><article class="opinion-content"><div class="opinion-heading">${icon("shield")} Rule text</div><div class="opinion-text">${String(item.text || "").split(/\n+/).filter(Boolean).map(paragraph => `<p>${escapeHTML(paragraph)}</p>`).join("")}</div></article>
      <aside class="document-sidebar"><h3>Rule record</h3><dl><dt>Citation</dt><dd>${escapeHTML(item.citation)}</dd><dt>Ruleset</dt><dd>${escapeHTML(item.ruleset)}</dd><dt>Jurisdiction</dt><dd>Federal</dd><dt>Release</dt><dd>${escapeHTML(item.release || "119-154")}</dd></dl></aside></div>`;
  } catch (error) {
    $("#document-content").innerHTML = `<div class="empty-results" style="margin:40px"><h3>Rule unavailable</h3><p>${escapeHTML(error.message)}</p></div>`;
  }
}

async function openStatute(title, section) {
  openModal("#document-modal");
  $("#document-content").innerHTML = `<div class="loading-block" style="padding:80px 20px"><div class="spinner"></div>Loading the U.S. Code section…</div>`;
  try {
    const params = new URLSearchParams({ title, section });
    const item = await api(`/api/uscode/section?${params}`);
    state.openItem = {
      id: item.id,
      type: "statute",
      title: item.title,
      citation: item.citation,
      source: item.source,
      source_url: item.source_url,
      snippet: item.snippet,
      release: item.release,
    };
    renderStatuteDocument(item);
  } catch (error) {
    $("#document-content").innerHTML = `<div class="empty-results" style="margin:40px"><h3>Section unavailable</h3><p>${escapeHTML(error.message)}</p></div>`;
  }
}

function renderStatuteDocument(item) {
  $("#document-content").innerHTML = `<header class="document-header">
    <div class="document-badges"><span class="case-type-badge">${icon("book")} United States Code</span><span class="case-type-badge">Release ${escapeHTML(item.release || "current")}</span></div>
    <h2 id="document-title">${escapeHTML(item.title)}</h2>
    <div class="document-citation">${escapeHTML(item.citation)}</div>
    <div class="document-meta">${escapeHTML(item.source)} · Current through public-law release ${escapeHTML(item.release || "119-154")}</div>
    <div class="document-actions"><button class="button primary small" data-action="save-current">${icon("bookmark")} Save to project</button><a class="button secondary small" href="${safeUrl(item.source_url)}" target="_blank" rel="noopener">${icon("arrow-up-right")} Official section</a></div>
  </header>
  <div class="document-body"><article class="opinion-content"><div class="opinion-heading">${icon("book")} Statutory text and notes</div><div class="opinion-text">${String(item.text || "").split(/\n+/).filter(Boolean).map(paragraph => `<p>${escapeHTML(paragraph)}</p>`).join("")}</div></article>
    <aside class="document-sidebar"><h3>Statute record</h3><dl><dt>Citation</dt><dd>${escapeHTML(item.citation)}</dd><dt>Jurisdiction</dt><dd>Federal</dd><dt>Release</dt><dd>${escapeHTML(item.release || "119-154")}</dd><dt>Source</dt><dd>${escapeHTML(item.source)}</dd></dl><h3>Research note</h3><p style="font-size:9px;color:#8993a3">Statutory notes and credits are included in the text. Check the official section for the latest amendments.</p></aside></div>`;
}

async function openCase(path) {
  openModal("#document-modal");
  $("#document-content").innerHTML = `<div class="loading-block" style="padding:80px 20px"><div class="spinner"></div>Loading the full opinion…</div>`;
  try {
    const item = await api(`/api/cases/document?path=${encodeURIComponent(path)}`);
    state.openItem = {
      id: item.id, type: "case", title: item.title, citation: item.citation,
      decision_date: item.decision_date, court: item.court, source: item.source,
      source_url: item.source_url, path: item.path,
      snippet: item.opinions?.[0]?.text?.slice(0, 500) || "U.S. Reports opinion",
    };
    renderCaseDocument(item);
  } catch (error) {
    $("#document-content").innerHTML = `<div class="empty-results" style="margin:40px"><h3>Opinion unavailable</h3><p>${escapeHTML(error.message)}</p></div>`;
  }
}

function opinionHTML(opinions) {
  if (!opinions?.length) return `<p>No opinion text is available in this record. Open the scanned source PDF.</p>`;
  return opinions.map(opinion => `<section class="opinion-section">
    <div class="opinion-heading">${icon("scale")} ${escapeHTML(opinion.type || "Opinion")}</div>
    ${opinion.author ? `<div class="opinion-author">${escapeHTML(opinion.author)}</div>` : ""}
    <div class="opinion-text">${String(opinion.text || "").split(/\n+/).filter(Boolean).map(paragraph => `<p>${escapeHTML(paragraph)}</p>`).join("")}</div>
  </section>`).join("<hr style='border:0;border-top:1px solid var(--line);margin:30px 0'>");
}

function renderCaseDocument(item) {
  $("#document-content").innerHTML = `<header class="document-header">
    <div class="document-badges"><span class="case-type-badge">${icon("scale")} U.S. Supreme Court</span><span class="case-type-badge">Verified CAP record</span></div>
    <h2 id="document-title">${escapeHTML(item.title)}</h2>
    <div class="document-citation">${escapeHTML(item.citation)}</div>
    <div class="document-meta">${escapeHTML(item.court)} · Decided ${escapeHTML(formatDate(item.decision_date))}${item.word_count ? ` · ${formatNumber(item.word_count)} words` : ""}</div>
    <div class="document-actions"><button class="button primary small" data-action="save-current">${icon("bookmark")} Save to project</button><a class="button secondary small" href="${safeUrl(item.source_url)}" target="_blank" rel="noopener">${icon("file")} Source PDF ${icon("arrow-up-right")}</a></div>
  </header>
  <div class="document-body"><article class="opinion-content">${opinionHTML(item.opinions)}</article>
    <aside class="document-sidebar"><h3>Authority record</h3><dl>
      <dt>Reporter</dt><dd>${escapeHTML(item.citation)}</dd>
      <dt>Court</dt><dd>${escapeHTML(item.court)}</dd>
      <dt>Decision date</dt><dd>${escapeHTML(formatDate(item.decision_date))}</dd>
      <dt>Source</dt><dd>${escapeHTML(item.source)}</dd>
    </dl>
    ${item.authorities?.length ? `<h3>Authorities cited</h3><div class="authority-list">${item.authorities.slice(0, 16).map(ref => ref.path ? `<button class="authority-link" data-action="open-case" data-path="${escapeHTML(ref.path)}">${escapeHTML(ref.citation)}</button>` : `<span class="authority-link">${escapeHTML(ref.citation)}</span>`).join("")}</div>` : ""}
    ${item.cited_by?.length ? `<h3 style="margin-top:20px">Cited by · ${formatNumber(item.cited_by_count)}</h3><div class="authority-list">${item.cited_by.map(ref => `<button class="authority-link" data-action="open-case" data-path="${escapeHTML(ref.path)}">${escapeHTML(ref.title)}${ref.citation ? ` — ${escapeHTML(ref.citation)}` : ""}</button>`).join("")}</div><p style="font-size:8px;color:#98a2b3;margin-top:8px">Citation network only; not an editorial treatment signal.</p>` : item.citation_network_available ? `<h3 style="margin-top:20px">Cited by</h3><p style="font-size:9px;color:#98a2b3">No citing opinions found in the indexed U.S. Reports corpus.</p>` : ""}
    </aside></div>`;
}

function openSourceByKey(key) {
  const item = findResultItem(key);
  if (!item) return;
  state.openItem = item;
  renderExternalDocument(item, item.snippet || item.agency || "Open the original public source to read this document.");
  openModal("#document-modal");
}

function renderExternalDocument(item, description) {
  $("#document-content").innerHTML = `<header class="document-header">
    <div class="document-badges"><span class="case-type-badge">${icon(typeIcon(item.type))} ${typeLabel(item.type)}</span></div>
    <h2 id="document-title">${escapeHTML(item.title)}</h2>
    <div class="document-citation">${escapeHTML(item.citation || "")}</div>
    <div class="document-meta">${escapeHTML(item.source || "")}${item.decision_date ? ` · ${escapeHTML(formatDate(item.decision_date))}` : ""}${item.agency ? ` · ${escapeHTML(item.agency)}` : ""}</div>
    <div class="document-actions"><button class="button primary small" data-action="save-current">${icon("bookmark")} Save to project</button><a class="button secondary small" href="${safeUrl(item.source_url)}" target="_blank" rel="noopener">${icon("arrow-up-right")} Open original source</a></div>
  </header>
  <div class="external-document"><div class="empty-icon">${icon("file")}</div><h3>Read the source document</h3><p>${escapeHTML(truncate(description, 1100))}</p><a class="button primary" href="${safeUrl(item.source_url)}" target="_blank" rel="noopener">Open ${escapeHTML(item.source || "source")} ${icon("arrow-up-right")}</a></div>`;
}

/* Projects */
function renderProjects() {
  updateProjectCount();
  const list = $("#project-list");
  const detail = $("#project-detail");
  if (!state.projects.length) {
    list.innerHTML = "";
    detail.innerHTML = `<div class="empty-project"><div class="empty-icon">${icon("folder")}</div><h3>No projects yet</h3><p>Create a project to start saving legal authorities and notes.</p><button class="button primary" data-action="new-project">${icon("plus")} New project</button></div>`;
    return;
  }
  const active = currentProject();
  if (active && state.currentProjectId !== active.id) state.currentProjectId = active.id;
  list.innerHTML = state.projects.map(project => `<button class="project-list-item ${project.id === active?.id ? "active" : ""}" data-action="select-project" data-id="${project.id}">
    <span class="project-list-icon">${icon("folder")}</span><span class="project-list-main"><strong>${escapeHTML(project.name)}</strong><span>${project.items?.length || 0} sources · ${project.notes?.length || 0} notes</span></span>${icon("chevron")}
  </button>`).join("");
  if (!active) { detail.innerHTML = ""; return; }
  const items = active.items || [];
  const notes = active.notes || [];
  detail.innerHTML = `<header class="project-detail-header"><div><h2>${escapeHTML(active.name)}</h2><p>${escapeHTML(active.description || "No description")} · Updated ${escapeHTML(formatDateTime(active.updatedAt))}</p></div>
    <div class="project-detail-actions"><button class="button secondary small" data-action="export-md">${icon("download")} Markdown</button><button class="button secondary small" data-action="export-json">${icon("download")} JSON</button><button class="button ghost small" data-action="delete-project" data-id="${active.id}" aria-label="Delete project">${icon("trash")}</button></div></header>
    <div class="project-stats"><span class="project-stat"><strong>${items.length}</strong> saved sources</span><span class="project-stat"><strong>${notes.length}</strong> research notes</span><span class="project-stat"><strong>${escapeHTML(formatDateTime(active.createdAt))}</strong> created</span></div>
    <section class="project-section"><div class="project-section-heading"><h3>Saved authorities</h3><span>${items.length ? "Source snapshots and links" : "Save sources from research results"}</span></div>
      ${items.length ? items.map(savedSourceHTML).join("") : `<div class="empty-project" style="padding:28px"><p>No authorities saved yet. Use “Save to project” on any search result.</p><a class="button secondary small" href="#research">Go to research</a></div>`}
    </section>
    <section class="project-section"><div class="project-section-heading"><h3>Research notes</h3><span>Stored only in this browser</span></div>
      <div class="note-form"><textarea id="note-input" maxlength="5000" placeholder="Add a research observation, question, or next step…"></textarea><button class="button secondary small" data-action="add-note">${icon("plus")} Add note</button></div>
      ${notes.map(note => `<div class="note-item"><p>${escapeHTML(note.text)}</p><div class="note-footer"><span>${escapeHTML(formatDateTime(note.createdAt))}</span><button class="icon-action danger" data-action="delete-note" data-id="${note.id}" aria-label="Delete note">${icon("trash")}</button></div></div>`).join("")}
    </section>`;
}

function savedSourceHTML(item) {
  const key = itemKey(item);
  return `<div class="saved-source"><span class="saved-source-icon">${icon(typeIcon(item.type))}</span><div class="saved-source-main"><h4>${escapeHTML(item.title)}</h4><p>${escapeHTML(item.citation || typeLabel(item.type))} · ${escapeHTML(item.source || "Public source")}</p><a href="${safeUrl(item.source_url)}" target="_blank" rel="noopener">Open original source ${icon("arrow-up-right")}</a></div>
    <div class="saved-source-actions"><button class="icon-action" data-action="open-saved" data-key="${escapeHTML(key)}" aria-label="View saved source">${icon("book")}</button><button class="icon-action danger" data-action="remove-item" data-key="${escapeHTML(key)}" aria-label="Remove source">${icon("trash")}</button></div></div>`;
}

function saveItem(item) {
  if (!item) return;
  const project = ensureProject();
  project.items ||= [];
  if (project.items.some(saved => itemKey(saved) === itemKey(item))) {
    toast("That authority is already in this project.");
    return;
  }
  project.items.unshift({
    id: item.id || itemKey(item), type: item.type || "source", title: item.title,
    citation: item.citation || "", source: item.source || item.kind || "", source_url: item.source_url || item.url || "",
    path: item.path || null, decision_date: item.decision_date || null,
    snippet: item.snippet || "", savedAt: new Date().toISOString(),
  });
  project.updatedAt = new Date().toISOString();
  state.currentProjectId = project.id;
  persistProjects();
  toast(`Saved to “${project.name}”.`);
  if (state.results) renderResults();
  if (state.route === "projects") renderProjects();
}

function saveCurrentItem() {
  if (state.openItem) saveItem(state.openItem);
}

function selectProject(id) {
  if (!state.projects.some(project => project.id === id)) return;
  state.currentProjectId = id;
  localStorage.setItem(CURRENT_PROJECT_KEY, id);
  renderProjects();
}

function deleteProject(id) {
  const project = state.projects.find(item => item.id === id);
  if (!project) return;
  if (!window.confirm(`Delete “${project.name}” and its saved research?`)) return;
  state.projects = state.projects.filter(item => item.id !== id);
  state.currentProjectId = state.projects[0]?.id || null;
  persistProjects();
  renderProjects();
  toast("Project deleted.");
}

function addNote() {
  const input = $("#note-input");
  const text = input?.value.trim();
  if (!text) { toast("Write a note before adding it.", "error"); return; }
  const project = ensureProject();
  project.notes ||= [];
  project.notes.unshift({ id: uid(), text, createdAt: new Date().toISOString() });
  project.updatedAt = new Date().toISOString();
  persistProjects();
  renderProjects();
  toast("Note added.");
}

function deleteNote(id) {
  const project = currentProject();
  if (!project) return;
  project.notes = (project.notes || []).filter(note => note.id !== id);
  project.updatedAt = new Date().toISOString();
  persistProjects();
  renderProjects();
}

function removeSavedItem(key) {
  const project = currentProject();
  if (!project) return;
  project.items = (project.items || []).filter(item => itemKey(item) !== key);
  project.updatedAt = new Date().toISOString();
  persistProjects();
  renderProjects();
  toast("Authority removed from the project.");
}

function openSavedItem(key) {
  const project = currentProject();
  const item = project?.items?.find(saved => itemKey(saved) === key);
  if (!item) return;
  if (item.path) openCase(item.path);
  else {
    state.openItem = item;
    renderExternalDocument(item, item.snippet || "Open the original source to inspect this saved authority.");
    openModal("#document-modal");
  }
}

function openProjectModal() {
  $("#project-form").reset();
  openModal("#project-modal");
  $("#project-name").focus();
}

function createProject(event) {
  event.preventDefault();
  const name = $("#project-name").value.trim();
  if (!name) return;
  const project = {
    id: uid(), name, description: $("#project-description").value.trim(),
    items: [], notes: [], createdAt: new Date().toISOString(), updatedAt: new Date().toISOString(),
  };
  state.projects.unshift(project);
  state.currentProjectId = project.id;
  persistProjects();
  closeModal("#project-modal");
  if (location.hash !== "#projects") location.hash = "projects";
  renderProjects();
  toast("Project created.");
}

function downloadFile(filename, content, type) {
  const blob = new Blob([content], { type });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function exportProject(format) {
  const project = currentProject();
  if (!project) return;
  const slug = project.name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "citelaw-project";
  if (format === "json") {
    downloadFile(`${slug}.json`, JSON.stringify(project, null, 2), "application/json");
  } else {
    const lines = [`# ${project.name}`, "", project.description || "", "", `Exported from Citelaw on ${new Date().toLocaleDateString()}`, "", "## Saved authorities", ""];
    for (const [index, item] of (project.items || []).entries()) {
      lines.push(`${index + 1}. **${item.title}**${item.citation ? ` — ${item.citation}` : ""}`);
      if (item.source) lines.push(`   - Source: ${item.source}`);
      if (item.source_url) lines.push(`   - Link: ${item.source_url}`);
      if (item.snippet) lines.push(`   - Note: ${item.snippet}`);
      lines.push("");
    }
    lines.push("## Research notes", "");
    for (const note of project.notes || []) lines.push(`- ${note.text} (${formatDateTime(note.createdAt)})`);
    lines.push("", "---", "Legal information, not legal advice. Verify all authorities before use.");
    downloadFile(`${slug}.md`, lines.join("\n"), "text/markdown");
  }
  toast(`Exported ${format === "json" ? "JSON" : "Markdown"}.`);
}

/* Citation verification */
function updateCitationCount() {
  const length = $("#citation-text").value.length;
  $("#citation-char-count").textContent = `${new Intl.NumberFormat("en-US").format(length)} / 50,000`;
}

function loadCitationExample() {
  $("#citation-text").value = "See Brown v. Board of Education, 347 U.S. 483 (1954). The requirements for an individualized education program appear at 34 C.F.R. § 300.320.";
  updateCitationCount();
  $("#citation-text").focus();
}

async function verifyCitations() {
  const text = $("#citation-text").value.trim();
  if (!text) { toast("Paste a passage containing citations first.", "error"); return; }
  const button = $('[data-action="verify-citations"]');
  button.disabled = true;
  button.innerHTML = `${icon("clock")} Checking…`;
  $("#citation-results").innerHTML = `<div class="loading-block"><div class="spinner"></div>Checking citations against public records…</div>`;
  try {
    const data = await api("/api/citations/verify", { method: "POST", body: JSON.stringify({ text }) });
    state.citationResults = data;
    renderCitationResults(data);
  } catch (error) {
    $("#citation-results").innerHTML = `<div class="empty-results"><h3>Citation check unavailable</h3><p>${escapeHTML(error.message)}</p></div>`;
  } finally {
    button.disabled = false;
    button.innerHTML = `${icon("check")} Check citations`;
  }
}

function renderCitationResults(data) {
  const target = $("#citation-results");
  if (!data.count) {
    target.innerHTML = `<div class="empty-results"><h3>No supported citations found</h3><p>Try a U.S. Reports citation such as 347 U.S. 483 or a C.F.R. section such as 34 C.F.R. § 300.320.</p></div>`;
    return;
  }
  target.innerHTML = `<div class="citation-summary"><span class="citation-summary-icon">${icon("check")}</span><div><strong>${data.verified} of ${data.count} citations matched a primary source</strong><p>Existence and source location verified. Review the authority to assess its meaning and precedential status.</p></div></div>
    <div class="citation-result-list">${data.results.map((result, index) => `<div class="citation-result">
      <span class="citation-result-status ${result.status}">${icon(result.status === "verified" ? "check" : "info")}</span>
      <div class="citation-result-main"><h4>${escapeHTML(result.title)}</h4><p>${escapeHTML(result.normalized)} · ${escapeHTML(result.source)}</p>
        ${result.status === "verified" ? `<div style="display:flex;gap:10px;align-items:center;margin-top:6px">${result.path ? `<button class="text-button" data-action="open-case" data-path="${escapeHTML(result.path)}">Read case</button>` : ""}${result.url ? `<a href="${safeUrl(result.url)}" target="_blank" rel="noopener">View source ${icon("arrow-up-right")}</a>` : ""}<button class="text-button" data-action="save-citation" data-index="${index}">Save</button></div>` : ""}
      </div><span class="citation-result-badge ${result.status}">${result.status}</span>
    </div>`).join("")}</div>`;
}

function saveCitationResult(index) {
  const result = state.citationResults?.results?.[index];
  if (!result || result.status !== "verified") return;
  saveItem({
    id: `citation-${result.normalized}`, type: result.path ? "case" : "regulation",
    title: result.title, citation: result.normalized, source: result.source,
    source_url: result.url, path: result.path || null,
  });
}

/* Events */
document.addEventListener("click", event => {
  const trigger = event.target.closest("[data-action]");
  if (!trigger) return;
  const action = trigger.dataset.action;
  const { id, key, path, filter, query, mode, prompt, authMode, question, index } = trigger.dataset;

  if (action === "open-sidebar") openSidebar();
  else if (action === "close-sidebar") closeSidebar();
  else if (action === "close-announcement") $("#announcement").hidden = true;
  else if (action === "open-auth") openAuth(authMode || "signup");
  else if (action === "close-auth") closeAuth();
  else if (action === "auth-tab") setAuthMode(authMode);
  else if (action === "profile-menu") profileMenu();
  else if (action === "sign-out") signOut();
  else if (action === "toggle-project-menu") { renderProjectMenu(); togglePopover("project-menu", trigger); }
  else if (action === "toggle-prompt-menu") togglePopover("prompt-menu", trigger);
  else if (action === "toggle-mode-menu") togglePopover("mode-menu", trigger);
  else if (action === "toggle-jurisdiction-menu") togglePopover("jurisdiction-menu", trigger);
  else if (action === "toggle-files-menu") togglePopover("files-menu", trigger);
  else if (action === "set-mode") setMode(mode);
  else if (action === "set-jurisdiction") {
    const labels = { all: "Jurisdiction", cases: "Case law", statutes: "U.S. Code", state_law: "State & local", regulations: "Regulations", register: "Federal Register", rules: "Court rules", dockets: "Dockets" };
    setJurisdiction(filter, labels[filter] || "Jurisdiction");
  }
  else if (action === "choose-project") chooseProject(id);
  else if (action === "use-prompt") { $("#ask-input").value = prompt || ""; closePopovers(); $("#ask-input").focus(); }
  else if (action === "new-chat") newChat();
  else if (action === "scroll-to-library") location.hash = "library";
  else if (action === "open-documents") location.hash = "documents";
  else if (action === "attach-file") $("#file-input").click();
  else if (action === "remove-attachment") { state.attachments = state.attachments.filter(file => file.id !== id); renderFileChips(); }
  else if (action === "delete-file") deleteFile(id);
  else if (action === "copy-answer") {
    const answer = trigger.closest(".message-assistant")?.querySelector(".answer-body")?.innerText || "";
    navigator.clipboard.writeText(answer).then(() => toast("Answer copied.")).catch(() => toast("Copy failed.", "error"));
  }
  else if (action === "search-answer") {
    const last = [...state.chatHistory].reverse().find(turn => turn.role === "user")?.content;
    if (last) performSearch(last);
  }
  else if (action === "retry-answer") askQuestion(question || "");
  else if (action === "save-ask-source") {
    const source = state.askSources?.[Number(index)];
    if (source) saveItem(source);
  }
  else if (action === "open-document") openDocument(id);
  else if (action === "delete-document") deleteDocument(id);
  else if (action === "close-document-view") closeDocumentView();
  else if (action === "copy-document") {
    navigator.clipboard.writeText($("#document-viewer")?.dataset.content || "").then(() => toast("Draft copied.")).catch(() => toast("Copy failed.", "error"));
  }
  else if (action === "print-document") window.print();
  else if (action === "set-filter") {
    state.filter = filter;
    $$(".filter-chip").forEach(chip => chip.classList.toggle("active", chip.dataset.filter === filter));
  }
  else if (action === "suggestion") {
    state.filter = "all";
    $$(".filter-chip").forEach(chip => chip.classList.toggle("active", chip.dataset.filter === "all"));
    performSearch(query);
  }
  else if (action === "clear-search") clearSearch();
  else if (action === "retry-search") performSearch($("#ask-input").value);
  else if (action === "result-tab") { state.resultFilter = filter; renderResults(); }
  else if (action === "open-landmark") openLandmark(id);
  else if (action === "retry-landmarks") { state.landmarks = []; loadLandmarks(); }
  else if (action === "open-case") openCase(path);
  else if (action === "open-statute") openStatute(trigger.dataset.title, trigger.dataset.section);
  else if (action === "open-rule") openRule(id);
  else if (action === "open-state") openState(trigger.dataset.state);
  else if (action === "uscode-title") {
    $("#uscode-title-input").value = trigger.dataset.title;
    $("#uscode-section-input").focus();
  }
  else if (action === "open-source") openSourceByKey(key);
  else if (action === "save-item") saveItem(findResultItem(key));
  else if (action === "save-current") saveCurrentItem();
  else if (action === "load-more-volume") { state.volumeShown += 60; renderVolumeRows(); }
  else if (action === "load-more-reporter") { state.reporterVolumeShown += 60; renderReporterVolumeRows(); }
  else if (action === "new-project") openProjectModal();
  else if (action === "close-project-modal") closeModal("#project-modal");
  else if (action === "select-project") selectProject(id);
  else if (action === "delete-project") deleteProject(id);
  else if (action === "add-note") addNote();
  else if (action === "delete-note") deleteNote(id);
  else if (action === "remove-item") removeSavedItem(key);
  else if (action === "open-saved") openSavedItem(key);
  else if (action === "export-md") exportProject("md");
  else if (action === "export-json") exportProject("json");
  else if (action === "citation-example") loadCitationExample();
  else if (action === "verify-citations") verifyCitations();
  else if (action === "save-citation") saveCitationResult(Number(trigger.dataset.index));
  else if (action === "ai-brief") generateAiBrief();
  else if (action === "source-digest") renderDigest(state.results?.digest);
  else if (action === "close-modal") closeModal("#document-modal");
});

$("#ask-form").addEventListener("submit", event => {
  event.preventDefault();
  const question = $("#ask-input").value.trim();
  if (state.mode === "search") performSearch(question);
  else askQuestion(question);
});

$("#followup-form").addEventListener("submit", event => {
  event.preventDefault();
  askQuestion($("#followup-input").value, { followup: true });
});

$("#ask-input").addEventListener("input", event => {
  $("#send-button").disabled = event.target.value.trim().length < 2;
});
$("#followup-input").addEventListener("input", event => {
  $("#followup-send").disabled = event.target.value.trim().length < 2;
});

$("#file-input").addEventListener("change", event => {
  uploadFiles(event.target.files);
  event.target.value = "";
});

$("#auth-form").addEventListener("submit", saveProfile);
$("#draft-form").addEventListener("submit", draftDocument);

const dropzone = $("#dropzone");
if (dropzone) {
  ["dragenter", "dragover"].forEach(name => dropzone.addEventListener(name, event => {
    event.preventDefault();
    dropzone.classList.add("drag");
  }));
  ["dragleave", "drop"].forEach(name => dropzone.addEventListener(name, event => {
    event.preventDefault();
    dropzone.classList.remove("drag");
  }));
  dropzone.addEventListener("drop", event => uploadFiles(event.dataTransfer.files));
}

document.addEventListener("click", event => {
  if (!event.target.closest(".popover") && !event.target.closest("[data-action*='toggle-']") && !event.target.closest('[data-action="profile-menu"]')) closePopovers();
});

$("#reporter-form").addEventListener("submit", event => {
  event.preventDefault();
  const slug = $("#reporter-select").value;
  const volume = $("#reporter-volume-select").value;
  if (!slug || !volume) {
    toast("Choose a reporter and volume.", "error");
    return;
  }
  loadReporterVolume(slug, volume);
});

$("#reporter-select").addEventListener("change", populateReporterVolumes);

$("#uscode-form").addEventListener("submit", event => {
  event.preventDefault();
  const title = $("#uscode-title-input").value.trim();
  const section = $("#uscode-section-input").value.trim();
  if (!title || !section) {
    toast("Enter a U.S. Code title and section.", "error");
    return;
  }
  openStatute(title, section);
});

$("#volume-form").addEventListener("submit", event => {
  event.preventDefault();
  const volume = Number($("#volume-input").value);
  if (!Number.isInteger(volume) || volume < 1 || volume > 572) {
    toast("Enter a volume from 1 to 572.", "error");
    return;
  }
  loadVolume(volume);
});

$("#project-form").addEventListener("submit", createProject);
$("#citation-text").addEventListener("input", updateCitationCount);

document.addEventListener("input", event => {
  if (event.target.id === "volume-filter") {
    state.volumeFilter = event.target.value;
    state.volumeShown = 60;
    renderVolumeRows();
  }
  if (event.target.id === "reporter-volume-filter") {
    state.reporterVolumeFilter = event.target.value;
    state.reporterVolumeShown = 60;
    renderReporterVolumeRows();
  }
});

document.addEventListener("keydown", event => {
  const tag = document.activeElement?.tagName;
  if (event.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(tag)) {
    event.preventDefault();
    if (location.hash && location.hash !== "#research") location.hash = "research";
    setTimeout(() => $("#ask-input").focus(), 30);
  }
  if (event.key === "Escape") {
    if ($("#document-modal").classList.contains("open")) closeModal("#document-modal");
    else if ($("#project-modal").classList.contains("open")) closeModal("#project-modal");
    else if ($("#auth-modal").classList.contains("open")) closeAuth();
    else { closePopovers(); closeSidebar(); }
  }
});

window.addEventListener("hashchange", handleRoute);

handleRoute();
updateProjectCount();
persistProjects();
renderHomeLandmarks();
renderSources();
loadLandmarks();
loadSources();
renderProfile();
fetchProfile();
renderProjectMenu();
loadFiles();
loadDocuments();
api("/api/health").then(data => {
  state.aiConfigured = Boolean(data.ai_configured);
  state.aiModel = data.ai_model || null;
  if (data.uscode_sections) {
    const count = $("#uscode-section-count");
    if (count) count.textContent = `${formatNumber(data.uscode_sections)} sections`;
  }
  if (state.results) renderDigest(state.results.digest);
}).catch(() => {
  const status = $(".source-status-card .status-heading");
  if (status) status.innerHTML = `<span class="status-dot" style="background:#d99a38"></span> Source status unavailable`;
});
