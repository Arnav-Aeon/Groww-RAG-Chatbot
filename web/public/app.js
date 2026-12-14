"use strict";

const ALLOWED_URLS = new Set([
  "https://groww.in/mutual-funds/amc/hdfc-mutual-funds",
  "https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth",
  "https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth",
  "https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth",
  "https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
]);

const RULE_LABELS = {
  null: "No refusal — the answer is grounded in retrieved chunks.",
  empty: "No question was provided.",
  pii: "Guardrail 1 fired: personal or account information refused.",
  advice: "Guardrail 2 fired: investment advice refused.",
  performance: "Guardrail 3 fired: return comparison refused.",
  out_of_corpus: "Guardrail 4 fired: outside the five-page corpus.",
  low_confidence: "No answer served: retrieval confidence was too low.",
  grounding: "Answer downgraded: a number was not present in the context.",
  generator_error: "Generation failed; no unsourced fallback was shown.",
};

const chat = document.getElementById("chat");
const dock = document.querySelector(".dock");
const form = document.getElementById("composer");
const input = document.getElementById("question");
const sendButton = document.getElementById("send");
const chips = document.getElementById("chips");
const footerDate = document.getElementById("footer-date");

const state = { busy: false, lastQuestion: null };
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function scrollToEnd() {
  requestAnimationFrame(() => {
    window.scrollTo({ top: document.body.scrollHeight, behavior: reducedMotion ? "auto" : "smooth" });
  });
}

function setBusy(busy) {
  state.busy = busy;
  sendButton.disabled = busy;
  input.disabled = busy;
  chat.setAttribute("aria-busy", busy ? "true" : "false");
}

/* ------------------------------------------------------------------ */
/* rendering                                                           */
/* ------------------------------------------------------------------ */

function turn(role) {
  const wrap = el("div", "turn");
  const bubble = el("div", role === "user" ? "bubble-user" : "bubble-assistant");
  if (role === "assistant") {
    const label = el("div", "assistant-label");
    label.append(el("span", "dot"), el("span", null, "Facts only · Groww"));
    bubble.append(label);
  }
  wrap.append(bubble);
  chat.append(wrap);
  dock.classList.add("has-messages");
  return bubble;
}

function renderUser(text) {
  const bubble = turn("user");
  bubble.textContent = text;
  scrollToEnd();
}

function thinkingBubble() {
  const bubble = turn("assistant");
  const row = el("div", "thinking");
  row.append(el("span"), el("span"), el("span"));
  bubble.append(row);
  scrollToEnd();
  return bubble.parentElement;
}

function citationCard(url) {
  const card = el("div", "citation-card");
  card.append(el("span", "source-label", "Official source · Groww"));
  if (ALLOWED_URLS.has(url)) {
    const link = document.createElement("a");
    link.href = url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = "groww.in";
    link.title = url;
    card.append(link);
    card.append(el("span", "domain", "· " + new URL(url).pathname.replace(/^\/mutual-funds\//, "")));
  } else {
    card.append(el("span", "domain", "Source link withheld by validation"));
  }
  return card;
}

function ruleLabel(rule) {
  return RULE_LABELS[rule] || String(rule || "");
}

function traceBlock(trace) {
  const details = el("details", "trace");
  details.append(el("summary", null, "Why this answer"));

  const body = el("div", "trace-body");
  const rule = trace.rule === null || trace.rule === undefined ? "none" : trace.rule;
  body.append(el("p", "trace-row", ruleLabel(rule === "none" ? null : rule)));

  if (trace.resolved_scheme) {
    const row = el("p", "trace-row");
    row.append(el("strong", null, "Resolved scheme: "), document.createTextNode(trace.resolved_scheme));
    body.append(row);
  }
  if (typeof trace.top_score === "number") {
    const row = el("p", "trace-row");
    row.append(el("strong", null, "Top score: "), document.createTextNode(trace.top_score.toFixed(3)));
    body.append(row);
  }
  for (const note of trace.notes || []) {
    body.append(el("p", "trace-row", note));
  }

  for (const hit of trace.hits || []) {
    const card = el("div", "hit");
    const head = el("div", "hit-head");
    head.append(
      el("span", "hit-field", hit.field || "field"),
      el("span", "hit-score", "score " + Number(hit.score).toFixed(3)),
    );
    card.append(head);
    card.append(el("p", "hit-preview", hit.preview || ""));
    if (hit.source_url) card.append(el("p", "hit-url", hit.source_url));
    body.append(card);
  }

  details.append(body);
  return details;
}

function actionsBlock(question, message) {
  const row = el("div", "actions");

  const again = el("button", "action", "Regenerate");
  again.type = "button";
  again.addEventListener("click", () => {
    if (!state.busy) send(question);
  });
  row.append(again);

  const clear = el("button", "action", "Clear chat");
  clear.type = "button";
  clear.addEventListener("click", clearChat);
  row.append(clear);

  return row;
}

function reveal(element, text, done) {
  const words = text.split(/(\s+)/).filter(Boolean);
  const caret = el("span", "caret");
  element.textContent = "";
  element.append(caret);

  if (reducedMotion || words.length < 6) {
    element.textContent = text;
    done();
    return;
  }

  const perWord = Math.min(24, Math.max(8, 900 / words.length));
  let index = 0;

  function step() {
    if (index >= words.length) {
      element.textContent = text;
      done();
      return;
    }
    caret.remove();
    element.append(document.createTextNode(words[index]));
    element.append(caret);
    index += 1;
    scrollToEnd();
    window.setTimeout(step, perWord);
  }
  step();
}

function renderAnswer(payload, question) {
  const bubble = turn("assistant");
  const answer = el("p", "answer");
  bubble.append(answer);

  reveal(answer, payload.text || "", () => {
    if (payload.citation) bubble.append(citationCard(payload.citation));
    if (payload.last_updated) {
      bubble.append(el("p", "answer-footer", "Last updated from sources: " + payload.last_updated));
      footerDate.textContent = "Last updated from sources: " + payload.last_updated;
    }
    if (payload.trace) bubble.append(traceBlock(payload.trace));
    bubble.append(actionsBlock(question, payload));
    scrollToEnd();
  });
}

function renderError(payload, question, includeUser) {
  if (includeUser && payload.user_text) renderUser(payload.user_text);

  const bubble = turn("assistant");
  bubble.classList.add("error-card");
  const label = bubble.querySelector(".assistant-label");
  if (label) label.remove();

  bubble.append(el("p", "error-text", payload.error || "Couldn't fetch an answer right now. Please try again."));
  if (payload.citation) bubble.append(citationCard(payload.citation));

  const row = el("div", "actions");
  const retry = el("button", "action", "Try again");
  retry.type = "button";
  retry.addEventListener("click", () => {
    if (!state.busy) send(question);
  });
  row.append(retry);

  const clear = el("button", "action", "Clear chat");
  clear.type = "button";
  clear.addEventListener("click", clearChat);
  row.append(clear);

  bubble.append(row);
  scrollToEnd();
}

/* ------------------------------------------------------------------ */
/* pipeline                                                            */
/* ------------------------------------------------------------------ */

async function send(question) {
  const text = String(question || "").trim();
  if (!text || state.busy) return;

  state.lastQuestion = text;
  setBusy(true);
  input.value = "";
  resize();

  const pending = thinkingBubble();
  let payload = null;
  let status = 0;

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text }),
    });
    status = response.status;
    payload = await response.json().catch(() => null);
  } catch (error) {
    payload = { ok: false, error: "Couldn't reach the service. Check your connection and try again." };
  } finally {
    pending.remove();
    setBusy(false);
  }

  if (!payload) {
    renderError({ error: "Couldn't fetch an answer right now. Please try again." }, text, false);
    return;
  }

  if (payload.ok === false) {
    renderError(payload, payload.user_text || text, Boolean(payload.user_text));
    return;
  }

  // The server is the authority on what may be shown or replayed. For a PII
  // refusal it returns the redacted bubble, so the raw value is never kept in
  // the DOM or in the Regenerate closure.
  const safeQuestion = payload.user_text || text;
  state.lastQuestion = safeQuestion;
  if (payload.user_text) renderUser(payload.user_text);
  renderAnswer(payload, safeQuestion);
}

function clearChat() {
  chat.textContent = "";
  dock.classList.remove("has-messages");
  state.lastQuestion = null;
  footerDate.textContent = footerDate.dataset.default || footerDate.textContent;
  input.focus();
}

/* ------------------------------------------------------------------ */
/* input behavior                                                      */
/* ------------------------------------------------------------------ */

function resize() {
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 132) + "px";
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  send(input.value);
});

input.addEventListener("input", resize);
input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    send(input.value);
  }
});

chips.addEventListener("click", (event) => {
  const chip = event.target.closest(".chip");
  if (!chip) return;
  send(chip.dataset.question);
});

/* ------------------------------------------------------------------ */
/* startup                                                             */
/* ------------------------------------------------------------------ */

footerDate.dataset.default = footerDate.textContent;

(async function health() {
  try {
    const response = await fetch("/api/health");
    if (!response.ok) throw new Error("not ready");
    const data = await response.json();
    const date = new Date(data.fetched_at + "T00:00:00Z").toLocaleDateString("en-GB", {
      day: "2-digit",
      month: "short",
      year: "numeric",
      timeZone: "UTC",
    });
    footerDate.textContent = "Last updated from sources: " + date;
    footerDate.dataset.default = footerDate.textContent;
  } catch (error) {
    footerDate.textContent = "Source date unavailable";
  }
})();

input.focus();
resize();
