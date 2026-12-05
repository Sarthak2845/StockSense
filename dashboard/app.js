"use strict";

const byId = (id) => document.getElementById(id);
const channels = ["amazon", "flipkart", "website", "counter"];
const money = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" });
const date = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "medium" });
let session = null;
let socket = null;
let selected = null;
const queued = new Set();
const loading = new Map();
const dirty = new Set();
let refreshTimer;
let reconnectTimer;
let restockKey;
let travelAt = null;
let travelSpan = null;
const VIEWS = ["stock", "conflicts", "offers", "drifts", "profit", "suggestions", "whatif", "ask"];
const OWNER_ONLY = new Set(["offers", "profit", "suggestions", "whatif"]);

function element(tag, value, className) {
  const node = document.createElement(tag);
  if (value !== undefined) node.textContent = value;
  if (className) node.className = className;
  return node;
}

function feedback(message) {
  byId("feedback").textContent = message;
  byId("feedback").hidden = !message;
}

async function api(path, { body, key, method = body ? "POST" : "GET" } = {}) {
  const active = session;
  const headers = {};
  if (active) headers.Authorization = "Bearer " + active.access_token;
  if (body) headers["Content-Type"] = "application/json";
  if (key) headers["Idempotency-Key"] = key;
  const response = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  if (active && active !== session) throw new Error("Session changed.");
  if (response.status === 401 && active) signOut("Your session ended. Sign in again.");
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Check the form and try again.");
  return data;
}

function showView() {
  const allowed = VIEWS.filter((id) => session?.role === "owner" || !OWNER_ONLY.has(id));
  const fragment = location.hash.slice(1);
  const view = allowed.includes(fragment) ? fragment : "stock";
  for (const id of VIEWS) byId(id).hidden = id !== view;
  for (const link of document.querySelectorAll("nav a")) {
    if (link.hash === "#" + view) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (session && loaders[view]) enqueue(view);
}

function signOut(message = "") {
  session = null;
  socket?.close();
  socket = null;
  clearTimeout(reconnectTimer);
  clearTimeout(refreshTimer);
  refreshTimer = undefined;
  queued.clear();
  loading.clear();
  dirty.clear();
  selected = null;
  restockKey = undefined;
  travelAt = null;
  travelSpan = null;
  byId("restock").reset();
  byId("product-detail").hidden = true;
  byId("alerts").hidden = true;
  for (const id of ["product-rows", "conflict-list", "suggestion-list", "events", "whatif-result", "ask-answers",
    "alert-list", "offer-list", "drift-list", "drift-summary", "profit-totals", "profit-table", "customer-table",
    "travel-result"]) {
    byId(id).replaceChildren();
  }
  for (const id of ["whatif-form", "ask-form", "profit-form"]) byId(id).reset();
  byId("workspace").hidden = true;
  byId("logout").hidden = true;
  byId("connection").hidden = true;
  byId("login-view").hidden = false;
  byId("login").elements.username.focus();
  feedback(message);
}

function connect() {
  if (!session) return;
  const current = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws");
  socket = current;
  current.addEventListener("open", () => {
    if (socket === current) current.send(JSON.stringify({ token: session.access_token }));
  });
  current.addEventListener("message", (event) => {
    if (socket !== current) return;
    const message = JSON.parse(event.data);
    if (message.type === "ready") {
      byId("connection").textContent = "Live updates";
      enqueue("stock", "conflicts", "suggestions", "timeline", "drifts", "offers", "profit");
    } else if (message.type === "stock_changed") {
      enqueue("stock", "profit");
      if (selected?.id === message.product_id) enqueue("timeline");
    } else if (message.type === "conflict") {
      enqueue("conflicts", "offers");
    } else if (message.type === "suggestion") {
      enqueue("suggestions");
    } else if (message.type === "drift") {
      enqueue("drifts");
    } else if (message.type === "offer") {
      enqueue("offers");
    }
  });
  current.addEventListener("close", (event) => {
    if (socket !== current || !session) return;
    if (event.code === 4401) {
      signOut("Your session ended. Sign in again.");
      return;
    }
    byId("connection").textContent = "Reconnecting…";
    reconnectTimer = setTimeout(connect, 1500);
  });
}

function enqueue(...views) {
  for (const view of views) queued.add(view);
  if (!refreshTimer) {
    refreshTimer = setTimeout(() => {
      refreshTimer = undefined;
      const viewsToRefresh = [...queued];
      queued.clear();
      for (const view of viewsToRefresh) {
        if (loading.has(view)) {
          dirty.add(view);
          continue;
        }
        const active = session;
        const request = loaders[view]().catch((error) => {
          if (session && session === active) feedback(error.message);
        }).finally(() => {
          if (loading.get(view) !== request) return;
          loading.delete(view);
          if (dirty.delete(view)) enqueue(view);
        });
        loading.set(view, request);
      }
    }, 80);
  }
}

async function stock() {
  const data = await api("/products");
  const focus = document.activeElement?.dataset.product;
  const rows = data.map((product) => {
    const row = element("tr");
    if (selected?.id === product.id) row.dataset.selected = "";
    const cell = element("td");
    const button = element("button", product.sku + "  " + product.name, "product-button");
    button.type = "button";
    button.dataset.product = product.id;
    button.setAttribute("aria-pressed", String(selected?.id === product.id));
    button.addEventListener("click", () => {
      if (selected?.id !== product.id) {
        byId("restock").reset();
        restockKey = undefined;
        travelAt = null;
        travelSpan = null;
      }
      selected = product;
      for (const item of byId("product-rows").querySelectorAll("button")) {
        const active = item === button;
        item.closest("tr").toggleAttribute("data-selected", active);
        item.setAttribute("aria-pressed", String(active));
      }
      byId("product-detail").hidden = false;
      byId("timeline-heading").textContent = product.sku + " event timeline";
      byId("events").textContent = "Loading events…";
      enqueue("timeline");
    });
    cell.append(button);
    const onHand = element("td", product.on_hand);
    if (product.low_stock) {
      onHand.className = "low-stock";
      onHand.append(element("div", "Low stock", "meta"));
    }
    const cover = element("td", product.days_cover === null ? "—" : product.days_cover.toFixed(1));
    if (product.alert && !product.low_stock) cover.className = "low-stock";
    row.append(cell, onHand, cover, element("td", product.available),
      ...channels.map((channel) => element("td", product.channels?.[channel] ?? "—")));
    return row;
  });
  if (!rows.length) {
    const row = element("tr");
    const cell = element("td", "No products in the catalog.");
    cell.colSpan = 8;
    row.append(cell);
    rows.push(row);
  }
  byId("product-rows").replaceChildren(...rows);
  const alerts = data.filter((product) => product.alert);
  byId("alert-list").replaceChildren(...alerts.map((product) =>
    element("li", product.sku + " " + product.name + ": " + product.alert + " (" + product.on_hand + " on hand)")));
  byId("alerts").hidden = !alerts.length;
  if (focus) byId("product-rows").querySelector('[data-product="' + focus + '"]')?.focus({ preventScroll: true });
}

function localInput(moment) {
  const shifted = new Date(moment.getTime() - moment.getTimezoneOffset() * 60000);
  return shifted.toISOString().slice(0, 16);
}

function syncTravelControls() {
  if (!travelSpan) return;
  const range = byId("travel-range");
  const width = Math.max(travelSpan.last - travelSpan.first, 1);
  range.value = travelAt ? Math.round(((travelAt - travelSpan.first) / width) * 1000) : 1000;
  const at = byId("travel-at");
  at.min = localInput(travelSpan.first);
  at.max = localInput(travelSpan.last);
  if (document.activeElement !== at) at.value = localInput(travelAt || travelSpan.last);
}

function travelTo(moment) {
  if (!travelSpan) return;
  const clamped = new Date(Math.min(Math.max(moment, travelSpan.first), Date.now()));
  travelAt = Date.now() - clamped < 60000 ? null : clamped;
  syncTravelControls();
  enqueue("timeline");
}

async function timeline() {
  if (!selected) return;
  const product = selected;
  const moment = travelAt;
  const at = moment ? "?at=" + encodeURIComponent(moment.toISOString()) : "";
  const to = moment ? "?to=" + encodeURIComponent(moment.toISOString()) : "";
  const [data, past] = await Promise.all([
    api("/products/" + product.id + "/events" + to),
    api("/products/" + product.id + "/stock" + at),
  ]);
  if (selected !== product || travelAt !== moment) return;
  if (data.first_recorded_at) {
    travelSpan = { first: new Date(data.first_recorded_at), last: new Date() };
    syncTravelControls();
  }
  byId("travel-result").textContent = (moment ? "Stock at " + date.format(moment) : "Stock now") + ": " +
    past.stock + " units, from " + past.events_counted + (past.events_counted === 1 ? " event" : " events");
  const rows = data.events.map((event) => {
    const article = element("article", undefined, "entry");
    article.append(element("strong", event.type + "  " + (event.quantity > 0 ? "+" : "") + event.quantity));
    article.append(element("p", date.format(new Date(event.recorded_at)) + " / " +
      (event.channel || "internal") + (event.order_id ? " / " + event.order_id : ""), "meta"));
    if (event.note) article.append(element("p", event.note));
    return article;
  });
  byId("events").replaceChildren(...(rows.length ? rows : [element("p", "No events for this product.")]));
}

async function conflicts() {
  const data = await api("/conflicts");
  const open = new Set([...byId("conflict-list").querySelectorAll("details[open]")].map((node) => node.dataset.id));
  const rows = data.map((item) => {
    const article = element("article", undefined, "entry");
    const detail = element("details");
    detail.dataset.id = item.id;
    detail.open = open.has(String(item.id));
    detail.append(element("summary", "View scoring evidence"));
    const scores = item.scores?.candidates ?? [];
    for (const [candidate, score] of Object.entries(scores)) {
      detail.append(element("p", candidate + " " + (typeof score === "object" ? JSON.stringify(score) : score)));
    }
    article.append(
      element("strong", item.sku + " / " + date.format(new Date(item.created_at))),
      element("p", "Kept " + (item.winner_order || item.winner_channel || "—") + " / Cancelled " +
        (item.loser_order || item.loser_channel || "—"), "meta"),
      element("p", item.reason), detail,
    );
    return article;
  });
  byId("conflict-list").replaceChildren(...(rows.length ? rows : [element("p", "No conflicts recorded.")]));
}

async function suggestions() {
  if (session?.role !== "owner") return;
  const data = await api("/suggestions");
  const rows = data.map((item) => {
    const article = element("article", undefined, "entry");
    const actions = element("div", undefined, "actions");
    for (const [action, label] of [["approve", "Approve"], ["reject", "Reject"]]) {
      const button = element("button", label, action === "approve" ? "primary" : "");
      button.type = "button";
      button.addEventListener("click", async () => {
        if (!window.confirm(label + " this allocation suggestion?")) return;
        for (const control of actions.children) control.disabled = true;
        try {
          await api("/suggestions/" + item.id + "/" + action, { method: "POST" });
          enqueue("suggestions", "stock");
        } catch (error) {
          if (session) feedback(error.message);
          for (const control of actions.children) control.disabled = false;
        }
      });
      actions.append(button);
    }
    article.append(
      element("strong", item.sku + " / Reserve " + item.rule.units + " for " + item.rule.channel),
      element("p", money.format(item.whatif_result.rs_saved) + " estimated margin saved"),
      element("p", "Cancellations " + item.whatif_result.before_cancellations + " → " +
        item.whatif_result.after_cancellations + " / Conflicts " + item.evidence.conflict_ids.join(", "), "meta"),
      actions,
    );
    return article;
  });
  byId("suggestion-list").replaceChildren(...(rows.length ? rows : [element("p", "No pending suggestions.")]));
}

async function whatif() {
  const products = await api("/products");
  const select = byId("whatif-form").elements.product_id;
  const current = select.value;
  select.replaceChildren(...products.map(product => {
    const option = element("option", product.sku + " — " + product.name);
    option.value = product.id;
    return option;
  }));
  if (products.some(product => String(product.id) === current)) select.value = current;
  const form = select.form;
  const today = new Date();
  const first = new Date(today);
  first.setUTCDate(first.getUTCDate() - 29);
  form.elements.from.value ||= first.toISOString().slice(0, 10);
  form.elements.to.value ||= today.toISOString().slice(0, 10);
}

function showTrial(data) {
  const region = element("div", undefined, "table-region");
  const table = element("table");
  const head = table.createTHead().insertRow();
  for (const label of ["Policy", "Cancellations", "Lost margin"]) {
    const header = element("th", label);
    header.scope = "col";
    head.append(header);
  }
  const body = table.createTBody();
  for (const [label, values] of [["Current", data.before], ["Trial", data.after]]) {
    const row = body.insertRow();
    for (const value of [label, values.cancellations, money.format(values.lost_margin)]) row.append(element("td", value));
  }
  region.append(table);
  byId("whatif-result").replaceChildren(region, element("p", "Replayed " + data.events_replayed + " events."));
}

function chatAnswer(question, language, data) {
  const item = element("li", undefined, "entry");
  const answer = element("p", data.answer);
  answer.lang = language;
  item.append(element("strong", question), answer);
  if (data.sources.length) {
    const list = element("ul");
    for (const source of data.sources) {
      const row = element("li");
      const link = element("a", source.title);
      const detail = element("p", "", "source-detail");
      detail.hidden = true;
      if (source.url && source.url.startsWith("https://")) {
        link.href = source.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
      } else {
        link.href = "/ask/sources/" + encodeURIComponent(source.type) + "/" + encodeURIComponent(source.id);
        link.setAttribute("aria-expanded", "false");
        link.addEventListener("click", async (event) => {
          event.preventDefault();
          detail.hidden = !detail.hidden;
          link.setAttribute("aria-expanded", String(!detail.hidden));
          if (detail.hidden || detail.dataset.loaded) return;
          detail.textContent = "Loading source…";
          try {
            const record = await api(link.getAttribute("href"));
            detail.textContent = record.content;
            detail.dataset.loaded = "true";
          } catch (error) {
            detail.textContent = error.message;
          }
        });
      }
      row.append(link, detail);
      list.append(row);
    }
    item.append(list);
  }
  byId("ask-answers").prepend(item);
}

function dataTable(headers, rows) {
  const region = element("div", undefined, "table-region");
  const table = element("table");
  const head = table.createTHead().insertRow();
  for (const label of headers) {
    const header = element("th", label);
    header.scope = "col";
    head.append(header);
  }
  const body = table.createTBody();
  for (const values of rows) {
    const row = body.insertRow();
    for (const value of values) row.append(element("td", value));
  }
  if (!rows.length) {
    const cell = element("td", "Nothing recorded in this period.");
    cell.colSpan = headers.length;
    body.insertRow().append(cell);
  }
  region.append(table);
  return region;
}

const rupees = (value) => money.format(Number(value));

async function drifts() {
  const data = await api("/drifts");
  const rows = data.map((item) => {
    const article = element("article", undefined, "entry");
    const difference = item.theirs - item.ours;
    article.append(
      element("strong", item.sku + " on " + item.channel),
      element("p", item.channel + " shows " + item.theirs + ", StockSense says " + item.ours + " (" +
        (difference > 0 ? "+" : "") + difference + ")", "drift-numbers"),
      element("p", "Detected " + date.format(new Date(item.detected_at)), "meta"),
    );
    if (session?.role === "owner") {
      const button = element("button", "Push " + item.ours + " to " + item.channel, "primary");
      button.type = "button";
      button.addEventListener("click", async () => {
        button.disabled = true;
        try {
          const result = await api("/drifts/" + item.id + "/fix", { method: "POST" });
          byId("drift-summary").textContent = "Pushed " + result.pushed + " to " + result.channel + ".";
          enqueue("drifts");
        } catch (error) {
          if (session) feedback(error.message);
          button.disabled = false;
        }
      });
      article.append(element("div", undefined, "actions"));
      article.lastChild.append(button);
    }
    return article;
  });
  byId("drift-list").replaceChildren(...(rows.length ? rows : [element("p", "Every channel matches StockSense.")]));
}

async function offers() {
  if (session?.role !== "owner") return;
  const data = await api("/offers");
  const rows = data.map((item) => {
    const article = element("article", undefined, "entry");
    const actions = element("div", undefined, "actions");
    for (const [action, label] of [["approve", "Approve draft"], ["discard", "Discard"]]) {
      const button = element("button", label, action === "approve" ? "primary" : "");
      button.type = "button";
      button.addEventListener("click", async () => {
        for (const control of actions.children) control.disabled = true;
        try {
          await api("/offers/" + item.id + "/" + action, { method: "POST" });
          enqueue("offers");
        } catch (error) {
          if (session) feedback(error.message);
          for (const control of actions.children) control.disabled = false;
        }
      });
      actions.append(button);
    }
    const offer = item.substitute_sku ? "Substitute " + item.substitute_sku :
      item.restock_eta ? "Back in stock by " + item.restock_eta : "Notify on restock";
    const heading = element("strong", (item.order_id || "Order") + " / " + item.sku);
    heading.append(element("span", offer, "badge"));
    article.append(heading, element("p", item.message),
      element("p", item.channel + " / conflict " + item.conflict_id + " / " + date.format(new Date(item.created_at)), "meta"),
      actions);
    return article;
  });
  byId("offer-list").replaceChildren(...(rows.length ? rows : [element("p", "No drafts waiting for approval.")]));
}

async function profit() {
  if (session?.role !== "owner") return;
  const form = byId("profit-form");
  const group = form.elements.group.value;
  const days = form.elements.days.value;
  const [data, customers] = await Promise.all([
    api("/analytics/profit?group=" + group + "&days=" + days),
    api("/analytics/customers?days=" + days),
  ]);
  const stats = [["Kept orders", data.totals.orders], ["Units sold", data.totals.units],
    ["Revenue", rupees(data.totals.revenue)], ["Margin", rupees(data.totals.margin)]];
  byId("profit-totals").replaceChildren(...stats.map(([label, value]) => {
    const box = element("div", label, "stat");
    box.prepend(element("strong", value));
    return box;
  }));
  byId("profit-table").replaceChildren(group === "channel"
    ? dataTable(["Channel", "Orders", "Units", "Revenue", "Margin"],
      data.rows.map((row) => [row.name, row.orders, row.units, rupees(row.revenue), rupees(row.margin)]))
    : dataTable(["Order", "Channel", "Products", "Units", "Revenue", "Margin"],
      data.rows.map((row) => [row.order_id, row.channel, row.skus.join(", "), row.units, rupees(row.revenue),
        rupees(row.margin)])));
  byId("customer-table").replaceChildren(dataTable(["Customer", "Channel", "Lifetime value", "Orders here", "Margin here"],
    customers.map((row) => [row.customer, row.channel, rupees(row.lifetime_value), row.orders, rupees(row.margin)])));
}

const loaders = { stock, timeline, conflicts, suggestions, whatif, drifts, offers, profit };

byId("login").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  feedback("");
  try {
    session = await api("/auth/login", { body: Object.fromEntries(new FormData(event.target)) });
    event.target.reset();
    byId("login-view").hidden = true;
    byId("workspace").hidden = false;
    byId("logout").hidden = false;
    byId("connection").hidden = false;
    byId("connection").textContent = "Connecting…";
    byId("suggestions-link").hidden = session.role !== "owner";
    byId("whatif-link").hidden = session.role !== "owner";
    byId("restock").hidden = session.role !== "owner";
    byId("offers-link").hidden = session.role !== "owner";
    byId("profit-link").hidden = session.role !== "owner";
    byId("drift-check").hidden = session.role !== "owner";
    showView();
    connect();
  } catch (error) {
    feedback(error.message);
  } finally {
    button.disabled = false;
  }
});

byId("restock").addEventListener("input", () => { restockKey = undefined; });
byId("restock").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selected) return;
  const product = selected;
  const button = event.submitter;
  button.disabled = true;
  feedback("");
  const values = new FormData(event.target);
  restockKey ||= crypto.randomUUID();
  try {
    await api("/products/" + product.id + "/restock", {
      body: { quantity: Number(values.get("quantity")), note: values.get("note") || null }, key: restockKey,
    });
    if (selected === product) {
      event.target.reset();
      restockKey = undefined;
    }
    enqueue("stock", "timeline");
  } catch (error) {
    if (session) feedback(error.message);
  } finally {
    button.disabled = false;
  }
});
byId("logout").addEventListener("click", () => signOut());

byId("travel-range").addEventListener("input", (event) => {
  if (!travelSpan) return;
  const share = Number(event.target.value) / 1000;
  travelSpan.last = new Date();
  travelTo(new Date(travelSpan.first.getTime() + share * (travelSpan.last - travelSpan.first)));
});
byId("travel-at").addEventListener("change", (event) => {
  if (event.target.value) travelTo(new Date(event.target.value));
});
byId("travel-now").addEventListener("click", () => {
  travelAt = null;
  syncTravelControls();
  enqueue("timeline");
});
byId("profit-form").addEventListener("change", () => enqueue("profit"));
byId("drift-check").addEventListener("click", async (event) => {
  const button = event.target;
  button.disabled = true;
  byId("drift-summary").textContent = "Checking every channel…";
  try {
    const result = await api("/drifts/check", { method: "POST" });
    byId("drift-summary").textContent = "Checked " + result.checked + " listings: " + result.new_drifts +
      " new differences, " + result.open_drifts + " open" +
      (result.unreachable_channels.length ? ". Unreachable: " + result.unreachable_channels.join(", ") : ".");
    enqueue("drifts");
  } catch (error) {
    if (session) byId("drift-summary").textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
window.addEventListener("hashchange", showView);

byId("whatif-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  const values = new FormData(form);
  const button = event.submitter;
  button.disabled = true;
  byId("whatif-result").textContent = "Replaying…";
  try {
    const data = await api("/whatif", { body: {
      rule: { product_id: Number(values.get("product_id")), units: Number(values.get("units")),
        channel: values.get("channel"), kind: values.get("kind") },
      from: values.get("from"), to: values.get("to"),
    } });
    showTrial(data);
  } catch (error) {
    if (session) byId("whatif-result").textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

byId("ask-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  const input = form.elements.question;
  const question = input.value.trim();
  const language = form.elements.language.value;
  if (!question) return;
  const button = event.submitter;
  button.disabled = true;
  feedback("");
  try {
    const data = await api("/ask", { body: { question, language } });
    chatAnswer(question, language, data);
    if (input.value.trim() === question) input.value = "";
  } catch (error) {
    if (session) feedback(error.message);
  } finally {
    button.disabled = false;
  }
});
