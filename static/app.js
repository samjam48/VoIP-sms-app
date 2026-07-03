/* AA SMS Mini App — messenger-style frontend (vanilla JS, no build step).
   Sidebar of conversations/contacts scoped to the active profile; chat view
   with bubbles (theirs left, mine right) and a bottom composer. */

"use strict";

// --- State ---

let profiles = [];
let contacts = [];        // contacts for the active profile only
let history = [];         // history entries for the active profile only
let archivedNumbers = new Set();
let activeProfileId = null;
let activeThreadNumber = null;
let searchQuery = "";
let scrollChatToBottom = false;

// --- Helpers ---

const $ = (id) => document.getElementById(id);

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const message = body.error || body.aa_response || `HTTP ${response.status}`;
    const error = new Error(message);
    error.body = body;
    throw error;
  }
  return body;
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text ?? "";
  return div.innerHTML;
}

// Mirror of the backend's number normalisation, for client-side matching.
function normaliseNumber(raw) {
  let number = (raw || "").replace(/[\s\-().]/g, "");
  if (number.startsWith("00")) number = "+" + number.slice(2);
  else if (number.startsWith("0")) number = "+44" + number.slice(1);
  return number;
}

function contactForNumber(number) {
  return contacts.find((c) => c.number === number) || null;
}

function initials(name) {
  const parts = name.trim().split(/\s+/).slice(0, 2);
  return parts.map((p) => p[0]).join("").toUpperCase() || "#";
}

function formatTime(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}

function formatThreadTime(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const now = new Date();
  if (date.toDateString() === now.toDateString()) return formatTime(iso);
  return date.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

function formatDay(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const now = new Date();
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (date.toDateString() === now.toDateString()) return "Today";
  if (date.toDateString() === yesterday.toDateString()) return "Yesterday";
  return date.toLocaleDateString(undefined, {
    weekday: "short", day: "numeric", month: "short",
    year: date.getFullYear() === now.getFullYear() ? undefined : "numeric",
  });
}

function datetimeLocalToUtcIso(value) {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return date.toISOString().replace(/\.\d{3}Z$/, "Z");
}

// --- SMS length info (GSM-7 vs UCS-2 parts) ---

const GSM7_CHARS =
  "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?" +
  "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà";
const GSM7_EXTENDED = "€[]{}\\^|~";

function smsInfo(text) {
  let gsm = true;
  let units = 0;
  for (const ch of text) {
    if (GSM7_CHARS.includes(ch)) units += 1;
    else if (GSM7_EXTENDED.includes(ch)) units += 2;
    else { gsm = false; break; }
  }
  if (!gsm) {
    const length = [...text].length;
    return { length, parts: length <= 70 ? 1 : Math.ceil(length / 67) };
  }
  return { length: units, parts: units <= 160 ? 1 : Math.ceil(units / 153) };
}

function bindCounter(textareaId, counterId) {
  const update = () => {
    const info = smsInfo($(textareaId).value);
    const counter = $(counterId);
    counter.textContent = `${info.length} · ${info.parts} part${info.parts === 1 ? "" : "s"}`;
    counter.classList.toggle("multi-part", info.parts > 1);
  };
  $(textareaId).addEventListener("input", update);
  update();
}

// --- Profiles / switcher ---

function activeProfile() {
  return profiles.find((p) => p.id === activeProfileId) || null;
}

async function setActiveProfile(profileId) {
  if (!profiles.some((p) => p.id === profileId)) return;
  activeProfileId = profileId;
  activeThreadNumber = null;
  renderProfileSwitcher();
  closeChat();
  await refreshData();
  scheduleAutoRefresh();
}

window.setActiveProfile = setActiveProfile;

function renderProfileSwitcher() {
  const container = $("profile-switcher");
  container.innerHTML = "";
  profiles.forEach((profile) => {
    const pill = document.createElement("button");
    pill.type = "button";
    pill.className = "profile-pill" + (profile.id === activeProfileId ? " active" : "");
    pill.textContent = `${profile.name} (${profile.number})`;
    pill.addEventListener("click", () => setActiveProfile(profile.id));
    container.appendChild(pill);
  });
}

// --- Data loading (scoped to active profile) ---

async function refreshData() {
  [contacts, history, archivedNumbers] = await Promise.all([
    api(`/api/contacts?profile_id=${encodeURIComponent(activeProfileId)}`),
    api(`/api/history?profile_id=${encodeURIComponent(activeProfileId)}&limit=2000`),
    api(`/api/archived?profile_id=${encodeURIComponent(activeProfileId)}`),
  ]);
  archivedNumbers = new Set(archivedNumbers);
  renderContactDatalist();
  renderThreads();
  if (activeThreadNumber) renderChat();
}

// --- Threads (merged conversations + contacts) ---

function buildThreads() {
  const byNumber = new Map();

  // History is newest-first; keep the entry with the latest timestamp per number.
  history.forEach((entry) => {
    const number = entry.direction === "outbound" ? entry.to : entry.from;
    const existing = byNumber.get(number);
    if (!existing) {
      byNumber.set(number, { number, lastEntry: entry, contact: null });
      return;
    }
    if (
      !existing.lastEntry ||
      entry.timestamp > existing.lastEntry.timestamp
    ) {
      existing.lastEntry = entry;
    }
  });

  // Saved contacts → attach or add as message-less threads.
  contacts.forEach((contact) => {
    const existing = byNumber.get(contact.number);
    if (existing) existing.contact = contact;
    else byNumber.set(contact.number, { number: contact.number, lastEntry: null, contact });
  });

  let threads = [...byNumber.values()].filter((t) => !archivedNumbers.has(t.number));

  if (searchQuery) {
    const q = searchQuery.toLowerCase();
    threads = threads.filter((t) =>
      (t.contact && t.contact.name.toLowerCase().includes(q)) ||
      t.number.toLowerCase().includes(q)
    );
  }

  const withMessages = threads
    .filter((t) => t.lastEntry)
    .sort((a, b) => (a.lastEntry.timestamp < b.lastEntry.timestamp ? 1 : -1));
  const withoutMessages = threads
    .filter((t) => !t.lastEntry)
    .sort((a, b) => a.contact.name.localeCompare(b.contact.name));

  return { withMessages, withoutMessages };
}

function threadListItem(thread) {
  const name = thread.contact ? thread.contact.name : thread.number;
  const li = document.createElement("li");
  li.className = "thread-item" + (thread.number === activeThreadNumber ? " active" : "");

  let preview = "No messages yet";
  let time = "";
  if (thread.lastEntry) {
    const arrow = thread.lastEntry.direction === "outbound" ? "→" : "←";
    preview = `<span class="preview-direction">${arrow}</span> ${escapeHtml(thread.lastEntry.message)}`;
    time = formatThreadTime(thread.lastEntry.timestamp);
  }

  li.innerHTML = `
    <div class="thread-avatar">${escapeHtml(thread.contact ? initials(thread.contact.name) : "#")}</div>
    <div class="thread-body">
      <div class="thread-name-row">
        <span class="thread-name${thread.contact ? "" : " unsaved"}">${escapeHtml(name)}</span>
        <span class="thread-time">${escapeHtml(time)}</span>
      </div>
      <div class="thread-preview">${thread.lastEntry ? preview : '<em>No messages yet</em>'}</div>
    </div>`;

  li.addEventListener("click", () => openThread(thread.number));
  return li;
}

function renderThreads() {
  const list = $("thread-list");
  list.innerHTML = "";
  const { withMessages, withoutMessages } = buildThreads();

  $("thread-empty").classList.toggle(
    "hidden", withMessages.length + withoutMessages.length > 0
  );

  withMessages.forEach((thread) => list.appendChild(threadListItem(thread)));

  if (withoutMessages.length) {
    const label = document.createElement("li");
    label.className = "section-label";
    label.textContent = "Contacts";
    list.appendChild(label);
    withoutMessages.forEach((thread) => list.appendChild(threadListItem(thread)));
  }
}

// --- Chat view ---

function openThread(number) {
  activeThreadNumber = number;
  scrollChatToBottom = true;
  renderThreads();
  renderChat();
  $("chat-placeholder").classList.add("hidden");
  $("chat-view").classList.remove("hidden");
  $("composer-message").focus();
  scheduleAutoRefresh();
}

function closeChat() {
  $("chat-view").classList.add("hidden");
  $("chat-placeholder").classList.remove("hidden");
  scheduleAutoRefresh();
}

function renderChat() {
  const contact = contactForNumber(activeThreadNumber);
  const profile = activeProfile();
  const container = $("chat-messages");
  const stickToBottom = container.scrollHeight - container.scrollTop - container.clientHeight < 80;

  $("chat-title").textContent = contact ? contact.name : activeThreadNumber;
  $("chat-subtitle").textContent = contact
    ? `${activeThreadNumber} · via ${profile.name}`
    : `Unsaved number · via ${profile.name}`;
  $("chat-save-contact").classList.toggle("hidden", !!contact);
  $("chat-edit-contact").classList.toggle("hidden", !contact);

  container.innerHTML = "";

  const entries = history
    .filter((e) => (e.direction === "outbound" ? e.to : e.from) === activeThreadNumber)
    .sort((a, b) => a.timestamp.localeCompare(b.timestamp));

  if (entries.length === 0) {
    container.innerHTML =
      '<div class="chat-empty-note">No messages yet.<br>Say hello below.</div>';
    return;
  }

  let lastDay = null;
  entries.forEach((entry) => {
    const day = formatDay(entry.timestamp);
    if (day !== lastDay) {
      const divider = document.createElement("div");
      divider.className = "day-divider";
      divider.textContent = day;
      container.appendChild(divider);
      lastDay = day;
    }

    const row = document.createElement("div");
    const failed = entry.status === "failed";
    row.className = `bubble-row ${entry.direction}${failed ? " failed" : ""}`;

    const metaParts = [escapeHtml(formatTime(entry.timestamp))];
    if (entry.direction === "outbound" && (entry.status === "sent" || entry.status === "sent-email")) {
      if (entry.delivery_status === "delivered") {
        metaParts.push('<span class="delivered-tick" aria-label="delivered">✓✓</span>');
      } else {
        metaParts.push('<span class="sent-tick" aria-label="sent">✓</span>');
      }
    }
    if (entry.status === "dry-run") metaParts.push(escapeHtml("dry run"));
    if (failed) metaParts.push(escapeHtml("failed"));
    if (entry.status === "received-manual") metaParts.push(escapeHtml("logged manually"));
    if (entry.status === "received-email") metaParts.push(escapeHtml("via email"));
    if (entry.status === "sent-email") metaParts.push(escapeHtml("via email"));

    row.innerHTML = `
      <div class="bubble">${escapeHtml(entry.message)}</div>
      <div class="bubble-meta">${metaParts.join(" · ")}</div>
      ${failed && entry.aa_response
        ? `<div class="bubble-meta">${escapeHtml(entry.aa_response)}</div>`
        : ""}`;
    container.appendChild(row);
  });

  if (scrollChatToBottom || stickToBottom) {
    scrollChatToBottom = false;
    requestAnimationFrame(() => {
      container.scrollTop = container.scrollHeight;
    });
  }
}

// --- Sending ---

async function sendMessage(to, message) {
  return api("/api/send", {
    method: "POST",
    body: JSON.stringify({ profile_id: activeProfileId, to, message }),
  });
}

async function handleComposerSend(event) {
  event.preventDefault();
  const message = $("composer-message").value.trim();
  if (!message || !activeThreadNumber) return;

  const button = $("composer-send");
  button.disabled = true;
  button.textContent = "…";
  $("composer-feedback").classList.add("hidden");

  try {
    await sendMessage(activeThreadNumber, message);
    $("composer-message").value = "";
    $("composer-message").dispatchEvent(new Event("input"));
    scrollChatToBottom = true;
    await refreshData();
  } catch (error) {
    const feedback = $("composer-feedback");
    const raw = error.body && error.body.aa_response
      ? ` — ${error.body.aa_response}` : "";
    feedback.textContent = `Send failed: ${error.message}${raw}`;
    feedback.classList.remove("hidden");
    await refreshData(); // failed sends are still logged; show the bubble
  } finally {
    button.disabled = false;
    button.textContent = "Send";
  }
}

// --- Contact datalist / recipient resolution ---

function renderContactDatalist() {
  const datalist = $("contact-datalist");
  datalist.innerHTML = "";
  contacts.forEach((contact) => {
    const option = document.createElement("option");
    option.value = `${contact.name} — ${contact.number}`;
    datalist.appendChild(option);
  });
}

function resolveRecipient(input) {
  const trimmed = input.trim();
  const dashMatch = trimmed.match(/—\s*(\+?[\d\s\-().]+)\s*$/);
  if (dashMatch) return normaliseNumber(dashMatch[1]);
  const byName = contacts.find(
    (c) => c.name.toLowerCase() === trimmed.toLowerCase()
  );
  if (byName) return byName.number;
  return normaliseNumber(trimmed);
}

// --- New message modal ---

function openNewMessageModal() {
  const profile = activeProfile();
  $("new-message-hint").textContent =
    `Sending from ${profile.name} (${profile.number})`;
  $("new-message-to").value = "";
  $("new-message-text").value = "";
  $("new-message-text").dispatchEvent(new Event("input"));
  $("new-message-error").classList.add("hidden");
  $("new-message-modal").showModal();
}

async function handleNewMessageSend(event) {
  event.preventDefault();
  const to = resolveRecipient($("new-message-to").value);
  const message = $("new-message-text").value.trim();
  if (!to || !message) return;

  const button = $("new-message-send");
  button.disabled = true;
  try {
    const entry = await sendMessage(to, message);
    $("new-message-modal").close();
    await refreshData();
    openThread(entry.to);
  } catch (error) {
    const el = $("new-message-error");
    const raw = error.body && error.body.aa_response
      ? ` — ${error.body.aa_response}` : "";
    el.textContent = `Send failed: ${error.message}${raw}`;
    el.classList.remove("hidden");
    if (error.body && error.body.to) {
      // Failed sends are logged too; surface the thread behind the modal.
      await refreshData();
    }
  } finally {
    button.disabled = false;
  }
}

// --- Log reply modal ---

function populateProfileSelect(selectEl, selectedId) {
  selectEl.innerHTML = "";
  profiles.forEach((profile) => {
    const option = document.createElement("option");
    option.value = profile.id;
    option.textContent = `${profile.name} (${profile.number})`;
    if (profile.id === selectedId) option.selected = true;
    selectEl.appendChild(option);
  });
}

function openReplyModal(prefillNumber) {
  $("reply-from").value = prefillNumber || "";
  $("reply-message").value = "";
  $("reply-received-at").value = "";
  populateProfileSelect($("reply-profile"), activeProfileId);
  $("reply-form-error").classList.add("hidden");
  $("reply-modal").showModal();
}

async function handleReplySave(event) {
  event.preventDefault();
  const from = resolveRecipient($("reply-from").value);
  const payload = {
    from,
    profile_id: $("reply-profile").value,
    message: $("reply-message").value,
  };
  const receivedAt = datetimeLocalToUtcIso($("reply-received-at").value);
  if (receivedAt) payload.received_at = receivedAt;
  try {
    const entry = await api("/api/inbound", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    $("reply-modal").close();
    if (entry.profile_id === activeProfileId) {
      await refreshData();
      openThread(entry.from);
    }
  } catch (error) {
    const el = $("reply-form-error");
    el.textContent = error.message;
    el.classList.remove("hidden");
  }
}

// --- Contact add/edit modal ---

function openContactModal(contact, prefillNumber) {
  $("contact-modal-title").textContent = contact
    ? "Edit contact"
    : prefillNumber
      ? "Save contact"
      : "Add contact";
  $("contact-id").value = contact ? contact.id : "";
  $("contact-name").value = contact ? contact.name : "";
  $("contact-number").value = contact ? contact.number : (prefillNumber || "");
  $("contact-notes").value = contact ? contact.notes || "" : "";
  populateProfileSelect(
    $("contact-profile"),
    contact ? contact.profile_id : activeProfileId
  );
  $("contact-delete-btn").classList.toggle("hidden", !contact);
  $("contact-form-error").classList.add("hidden");
  $("contact-modal").showModal();
}

async function handleContactSave(event) {
  event.preventDefault();
  const id = $("contact-id").value;
  const payload = {
    name: $("contact-name").value,
    number: $("contact-number").value,
    profile_id: $("contact-profile").value,
    notes: $("contact-notes").value,
  };
  try {
    const saved = id
      ? await api(`/api/contacts/${id}`, { method: "PUT", body: JSON.stringify(payload) })
      : await api("/api/contacts", { method: "POST", body: JSON.stringify(payload) });
    $("contact-modal").close();
    // If the contact moved to another profile, its thread leaves this view.
    if (activeThreadNumber && saved.profile_id !== activeProfileId
        && saved.number === activeThreadNumber) {
      activeThreadNumber = null;
      closeChat();
    }
    await refreshData();
  } catch (error) {
    const el = $("contact-form-error");
    el.textContent = error.message;
    el.classList.remove("hidden");
  }
}

async function handleContactDelete() {
  const id = $("contact-id").value;
  const name = $("contact-name").value;
  if (!id || !confirm(`Delete contact "${name}"? Message history is kept.`)) return;
  await api(`/api/contacts/${id}`, { method: "DELETE" });
  $("contact-modal").close();
  await refreshData();
}

async function handleArchiveChat() {
  if (!activeThreadNumber) return;
  const contact = contactForNumber(activeThreadNumber);
  const label = contact ? contact.name : activeThreadNumber;
  const prompt = contact
    ? `Archive conversation with "${label}"? It will be hidden from your sidebar. New messages will bring it back.`
    : `Archive conversation with ${label}? It will be hidden from your sidebar. New messages will bring it back.`;
  if (!confirm(prompt)) return;

  await api("/api/archive", {
    method: "POST",
    body: JSON.stringify({
      profile_id: activeProfileId,
      number: activeThreadNumber,
    }),
  });
  activeThreadNumber = null;
  closeChat();
  await refreshData();
}

// --- Theme ---

function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("aa-sms-theme", theme);
}

function initTheme() {
  const saved = localStorage.getItem("aa-sms-theme");
  const preferred = saved ||
    (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  applyTheme(preferred);
  $("theme-toggle").addEventListener("click", () => {
    const current = document.documentElement.getAttribute("data-theme");
    applyTheme(current === "dark" ? "light" : "dark");
  });
  $("refresh-btn").addEventListener("click", () => {
    manualRefresh().catch(() => {});
  });
}

// --- Auto-refresh (email poller ingests in background) ---

const REFRESH_INTERVAL_IDLE_MS = 120_000;
const REFRESH_INTERVAL_CHAT_MS = 20_000;
let refreshTimer = null;
let manualRefreshInProgress = false;

async function manualRefresh() {
  if (manualRefreshInProgress) return;
  const button = $("refresh-btn");
  manualRefreshInProgress = true;
  button.disabled = true;
  button.classList.add("spinning");
  try {
    const result = await api("/api/poll-email", { method: "POST" });
    await refreshData();
    const count = result.count || 0;
    button.title = count
      ? `Found ${count} new message(s)`
      : "Up to date";
  } catch (error) {
    button.title = `Check failed: ${error.message}`;
  } finally {
    button.disabled = false;
    button.classList.remove("spinning");
    manualRefreshInProgress = false;
    setTimeout(() => {
      button.title = "Check for new messages";
    }, 3000);
  }
}

function scheduleAutoRefresh() {
  if (refreshTimer) clearInterval(refreshTimer);
  if (!activeProfileId) return;
  const interval = activeThreadNumber
    ? REFRESH_INTERVAL_CHAT_MS
    : REFRESH_INTERVAL_IDLE_MS;
  refreshTimer = setInterval(() => {
    refreshData().catch(() => {});
  }, interval);
}

// --- Init ---

async function init() {
  initTheme();

  profiles = await api("/api/profiles");
  if (profiles.length > 0) {
    activeProfileId = profiles[0].id;
    renderProfileSwitcher();
    await refreshData();
  }

  scheduleAutoRefresh();

  $("thread-search").addEventListener("input", (event) => {
    searchQuery = event.target.value.trim();
    renderThreads();
  });

  $("composer").addEventListener("submit", handleComposerSend);
  $("composer-message").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      $("composer").requestSubmit();
    }
  });
  bindCounter("composer-message", "composer-counter");
  bindCounter("new-message-text", "new-message-counter");

  $("new-message-btn").addEventListener("click", openNewMessageModal);
  $("new-message-form").addEventListener("submit", handleNewMessageSend);
  $("add-contact-btn").addEventListener("click", () => openContactModal(null, null));

  $("chat-log-reply").addEventListener("click", () => openReplyModal(activeThreadNumber));
  $("reply-form").addEventListener("submit", handleReplySave);

  $("chat-save-contact").addEventListener("click", () =>
    openContactModal(null, activeThreadNumber));
  $("chat-edit-contact").addEventListener("click", () =>
    openContactModal(contactForNumber(activeThreadNumber), null));
  $("chat-archive").addEventListener("click", () => {
    handleArchiveChat().catch((error) => {
      alert(`Archive failed: ${error.message}`);
    });
  });
  $("contact-form").addEventListener("submit", handleContactSave);
  $("contact-delete-btn").addEventListener("click", handleContactDelete);

  document.querySelectorAll("[data-close-modal]").forEach((button) => {
    button.addEventListener("click", () => button.closest("dialog").close());
  });
}

init().catch((error) => {
  document.body.insertAdjacentHTML(
    "afterbegin",
    `<div class="feedback feedback-error" style="margin:1rem">Failed to load app: ${escapeHtml(error.message)}</div>`
  );
});
