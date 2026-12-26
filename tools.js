"use strict";
// Side menu, Home, and the Phase 1 tools: Clean up, Boost, Uninstall, Disk map.
// It uses the helpers in dashboard.html, which loads first.
const ICONS = {
  health: "M3 12h4l2-6 4 12 3-8 1 2h4", quick: "M4 7h9M17 7h3M4 17h3M11 17h9M15 5v4M9 15v4",
  home: "M4 11l8-7 8 7v8a1 1 0 0 1-1 1h-4v-6H9v6H5a1 1 0 0 1-1-1z", clean: "M14 4l6 6M12 6l6 6-7 8H7l-3-3v-3zM8 12l5 5",
  boost: "M13 3L5 14h6l-1 7 9-12h-6z", map: "M4 4h9v16H4zM13 4h7v7h-7zM13 11h7v9h-7z", uninstall: "M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13M11 11v5M13 11v5",
  programs: "M4 5h16v11H4zM9 20h6M12 16v4", startup: "M12 4v8M7.5 7a7 7 0 1 0 9 0", files: "M9 8V4h7l4 4v9h-5M4 8h7l4 4v8H4z",
  overview: "M12 3l8 3c0 7-2 12-8 15-6-3-8-8-8-15zM9 12l2 2 4-4", network: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c5 5 5 13 0 18M12 3c-5 5-5 13 0 18",
  ports: "M6 11h12v9H6zM9 11V8a3 3 0 0 1 6 0", activity: "M5 6h14M5 12h14M5 18h9"};
const TINT = {health: "green", quick: "gray", home: "blue", clean: "aqua", boost: "orange", map: "violet", uninstall: "pink", programs: "blue", startup: "yellow", files: "green", overview: "red", network: "aqua", ports: "violet", activity: "gray"};
const TOOLS = {home: {label: "Home", draw: drawHome}, health: {label: "Health", draw: drawHealth}, quick: {label: "Small window and limits", draw: drawQuick}, clean: {label: "Clean up", draw: drawClean}, boost: {label: "Boost", draw: drawBoost},
  map: {label: "Disk map", draw: drawMap}, uninstall: {label: "Uninstall apps", draw: drawUninstall}};
const MENU = [["", ["home", "health"]], ["Clean and speed up", ["clean", "boost", "map", "uninstall"]], ["Control", ["programs", "startup", "files", "quick"]], ["Protect", ["overview", "network", "ports", "activity"]]];

function svg(tag, attrs, ...kids) {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  e.append(...kids); return e;
}
const tint = (e, name) => { e.style.setProperty("--tint", `var(--${name})`); return e; };
const icon = name => tint(el("span", {className: "icon"}, svg("svg", {viewBox: "0 0 24 24", "aria-hidden": "true"}, svg("path", {d: ICONS[name]}))), TINT[name]);
const focusKey = (e, key) => { e.dataset.focus = key; return e; };
const plural = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
function keepFocus(box, work) {
  const key = document.activeElement && document.activeElement.dataset.focus;
  work(box);
  if (key) { const f = [...box.querySelectorAll("[data-focus]")].find(e => e.dataset.focus === key); if (f) f.focus({preventScroll: true}); }
}
function go(name) {
  tab = name; $("search").value = ""; draw(); scrollTo(0, 0);
  if (name === "files") drawFiles(); else if (data[name] !== undefined) load(name);
}

// ---- talking to the server ----
const data = {health: null, quick: null, clean: null, boost: null, uninstall: null, map: null};
const said = {health: null, quick: null, clean: null, boost: null, uninstall: null, map: null};
const waiting = {};
async function ask(tool, body) {
  try {
    const r = await api("/api/tool", {tool, ...body}), {say: text, ok, ...rest} = r;
    if (Object.keys(rest).length) data[tool] = rest;
    if (text) said[tool] = {text, ok};
    return ok;
  } catch (e) { said[tool] = {text: e.message, ok: false}; fail(e); return false; }
}
async function load(tool, body = {}) {
  if (waiting[tool]) return;
  waiting[tool] = true;
  const ok = await ask(tool, tool === "map" ? {op: "view", path: mapPath, ...body} : {op: "view", ...body});
  waiting[tool] = false;
  if (tab === tool) draw();
  return ok;
}
const busyNow = tool => data[tool] && (data[tool].busy || data[tool].running);
setInterval(() => { if (!stopped && tab === "health") load("health"); }, 10000);
addEventListener("focus", () => refresh());
setInterval(() => { if (!stopped && data[tab] && busyNow(tab)) load(tab); }, 1000);
function sayBox(tool) { const s = said[tool]; return s ? el("div", {className: "saybox " + (s.ok ? "good" : "check"), role: "status"}, s.text) : null; }
const hero = (tool, title, text, ...buttons) => tint(el("div", {className: "hero"}, el("div", {}, el("strong", {}, title), text), ...buttons), TINT[tool]);
const fill = (box, ...kids) => box.replaceChildren(...kids.flat().filter(Boolean));

// ---- Home ----
function ring(name, used, total, color, detail) {
  const share = total ? used / total : 0, r = 40, round = 2 * Math.PI * r;
  const part = svg("circle", {class: "part", cx: 50, cy: 50, r, "stroke-dasharray": `${share * round} ${round}`, transform: "rotate(-90 50 50)"});
  return tint(el("div", {className: "ring" + (share > .9 ? " full" : "")}, svg("svg", {viewBox: "0 0 100 100", "aria-hidden": "true"}, svg("circle", {cx: 50, cy: 50, r}), part, svg("text", {x: 50, y: 57}, Math.round(share * 100) + "%")),
    el("div", {}, el("strong", {}, name), el("small", {}, detail), share > .9 ? el("small", {}, "Almost full") : null)), color);
}
function drawHome(box) {
  const m = state.memory, n = warnings(), check = state.findings.filter(f => !f.trusted).length - n;
  const s = el("button", {id: "homeStatus", className: !state.ready ? "wait" : n ? "high" : "good", onclick: () => go("overview")},
    !state.ready ? "First check is running. This can take a minute or two." : n ? `${plural(n, "warning")} to look at. Open Security` : "No warnings found",
    state.ready && check ? el("small", {}, `${plural(check, "item")} to check when you have time`) : null);
  s.style.cssText = "display:block;width:100%;text-align:left;border:0;margin-bottom:18px"; focusKey(s, "status");
  const tile = (name, title, text) => { const t = tint(el("button", {className: "tile", onclick: () => go(name)}, icon(name), el("span", {}, el("strong", {}, title), el("small", {}, text))), TINT[name]); return focusKey(t, "tile" + name); };
  const running = items(state.programs).filter(p => p.running), back = running.filter(p => p.state === "In background" && !["Part of Windows", "Details hidden by Windows"].includes(p.category));
  const top = sortRows(running, p => p.ram, -1).slice(0, 5);
  fill(box, s,
    el("div", {className: "rings"}, state.health ? scoreRing() : null, ring("Memory (RAM)", m.ramUsed, m.ram, "blue", `${gb(m.ramUsed)} of ${gb(m.ram)}`),
      state.disks.map((d, i) => ring(`Disk ${d.name}`, d.total - d.free, d.total, ["orange", "aqua"][i % 2], `${gb(d.free)} free of ${gb(d.total)}`))),
    el("div", {className: "tiles"}, tile("health", "Health", state.health ? state.health.issues.length ? plural(state.health.issues.length, "thing") + " to improve" : "Nothing to improve" : "Checking…"), tile("clean", "Clean up", "Free space by removing leftovers"), tile("boost", "Boost", "Close background apps you do not need now"),
      tile("map", "Disk map", "See which folders fill the disk"), tile("uninstall", "Uninstall apps", "Remove apps and what they leave"),
      tile("quick", "Small window and limits", "Keep RAM in view, and limit greedy apps"), tile("programs", "Apps and memory", `${plural(back.length, "app")} in the background`), tile("overview", "Security", n ? plural(n, "warning") : "Warnings, firewall and antivirus")),
    el("h3", {}, "Using the most memory now"),
    el("div", {className: "panel"}, top.map(p => {
      const i = el("i"); i.style.width = p.ram / (top[0].ram || 1) * 100 + "%";
      return focusKey(tint(el("button", {className: "top", title: p.purpose, onclick: () => openPanel(p.id)}, el("span", {}, p.title), el("div", {className: "bar"}, i), el("b", {}, gb(p.ram))), "blue"), "top" + p.id);
    })));
}

// ---- Health ----
function scoreRing() {
  const s = state.health.score, r = ring("Health", s, 100, s >= 80 ? "green" : s >= 60 ? "yellow" : "red", s >= 80 ? "Good" : s >= 60 ? "Could be better" : "Needs attention");
  r.className = "ring"; r.querySelector("text").textContent = s; r.querySelectorAll("small")[1]?.remove(); return r;
}
function drawHealth(box) {
  const h = state.health, w = (data.health || state).hardware;
  if (!h) { fill(box, el("p", {className: "note"}, "First check is running. This can take a minute or two.")); return; }
  const card = (title, value, text, warn) => el("div", {}, el("span", {}, title), el("strong", {className: warn ? "tag high" : ""}, value), text ? el("span", {}, text) : null);
  const b = w.battery, facts = [
    ...w.temperatures.filter(t => t.known).map(t => card(t.name + " temperature", t.degrees + " °C", t.name === "Battery" ? "" : t.degrees >= 95 ? "Very hot" : t.degrees >= 85 ? "Hot. Normal during heavy work" : "Normal", t.degrees >= (t.name === "Battery" ? 50 : 95))),
    b ? card("Battery charge", b.percent + "%", b.charging ? "Charging" : b.plugged ? "Plugged in" : b.minutes ? `About ${Math.floor(b.minutes / 60)} h ${b.minutes % 60} min left` : "On battery") : null,
    b && b.health !== null ? card("Battery condition", b.health + "% of new", b.cycles ? `Charged ${b.cycles} times` : "", b.health < 60) : null,
    ...w.disks.map(d => card(`Disk: ${d.name}`, d.health === "Healthy" ? "Healthy" : d.health || "Unknown", `${d.type === "Unspecified" ? "Disk" : d.type}, ${gb(d.size)}`, !["Healthy", "Unknown", ""].includes(d.health))),
    w.boot ? card("PC on since", w.boot, w.days >= 1 ? plural(Math.floor(w.days), "day") : "Less than a day") : null].filter(Boolean);
  const fix = i => i.fix && focusKey(el("button", {className: "main", onclick: () => i.fix === "win:security" ? load("health", {op: "security"}) : go(i.fix)}, i.label), "fix" + i.title);
  fill(box, el("div", {className: "rings"}, scoreRing(), el("p", {className: "note"}, "The score starts at 100. Each thing below takes points away, and shows how to win them back. It covers what PC Watch can measure, not everything about this PC.")),
    el("div", {className: "panel"}, el("h3", {}, h.issues.length ? "What you can improve" : "Nothing to improve now"), ...h.issues.map(i => el("div", {className: "issue"}, el("b", {}, `−${i.points}`), el("div", {}, el("strong", {}, i.title), el("small", {}, i.why)), fix(i) || null))),
    el("h3", {}, "Temperature, battery and disk"), el("div", {className: "facts"}, ...facts),
    el("p", {className: "note"}, w.temperatures.length ? "Temperatures come from sensors chosen by the PC maker, so other programs may show slightly different numbers." : "This PC does not share its temperature with apps."));
}

// ---- Small window, shortcut and RAM limits ----
async function quickDo(body) { said.quick = null; const ok = await ask("quick", body); await refresh(true); if (tab === "quick") draw(); return ok; }
function drawQuick(box) {
  const s = data.quick; if (!s) return;
  const limits = Object.entries(state.limits);
  const key = focusKey(el("select", {onchange: e => quickDo({op: "hotkey", key: e.target.value})}, ...(s.hotkeys || []).map(k => el("option", {value: k, selected: k === s.hotkey}, k))), "hotkey"); key.setAttribute("aria-label", "Keyboard shortcut");
  fill(box, hero("quick", s.mini ? "The small window is on" : "Small window", `It stays on top of other apps and shows RAM, processor, temperature and health. Drag it where you like.${s.miniError ? " It could not start: " + s.miniError : ""}`,
      focusKey(el("button", {className: "main big", disabled: !!s.miniError, onclick: () => quickDo({op: "mini", on: !s.mini})}, s.mini ? "Hide it" : "Show it"), "mini")),
    sayBox("quick"),
    tint(el("div", {className: "panel"}, el("h3", {}, "Keyboard shortcut"), el("div", {className: "issue"}, el("div", {}, "Shows or hides the small window from any app.", s.keyOk === false ? el("small", {className: "warn"}, "Another program already uses this shortcut. Choose a different one.") : null), key)), "blue"),
    tint(el("div", {className: "panel"}, el("h3", {}, "Icon near the clock"), el("div", {className: "issue"}, el("div", {}, "Click the shield to open PC Watch. Right-click it for Boost, Clean up and Health. If you do not see it, select the small arrow near the clock."))), "aqua"),
    tint(el("div", {className: "panel"}, el("h3", {}, "RAM limits"), ...(limits.length ? limits.map(([id, l]) => el("div", {className: "issue"}, el("div", {}, el("strong", {}, l.name), el("small", {}, `${l.close ? "Close it" : "Warn me"} above ${l.gb} GB of RAM${state.items[id] && state.items[id].running ? `. It uses ${gb(state.items[id].ram)} now.` : ". Not running now."}`)),
      state.items[id] ? focusKey(el("button", {onclick: () => openPanel(id)}, "Change"), "change" + id) : null, focusKey(el("button", {onclick: () => quickDo({op: "limit", id, gb: 0})}, "Remove"), "remove" + id)))
      : [el("div", {className: "empty"}, "No limits yet. Open Apps and memory, select More next to an app, and set its RAM limit there.")]), el("div", {className: "empty"}, el("button", {onclick: () => go("programs")}, "Choose an app"))), "orange"));
}
function limitBox(x) {
  if (x.type !== "program" || x.limitBlocked) return null;
  const l = x.limit, size = el("input", {type: "number", min: .1, step: .5, value: l ? l.gb : Math.max(1, Math.ceil(x.ram / 2 ** 30 * 2)), id: "limitSize"}), what = el("select", {id: "limitWhat"}, el("option", {value: "warn"}, "Warn me"), el("option", {value: "close", selected: !!(l && l.close)}, "Close the app"));
  size.setAttribute("aria-label", "RAM limit in GB"); what.setAttribute("aria-label", "What to do above the limit");
  const save = async n => { const ok = await ask("quick", {op: "limit", id: x.id, gb: n, close: what.value === "close"}); await refresh(true); drawPanel(); say(said.quick.text, ok); said.quick = null; };
  return el("div", {}, el("h3", {}, "RAM limit"), el("div", {className: "limit"}, "Above", size, "GB:", what, el("button", {className: "main", onclick: () => save(size.value)}, l ? "Save limit" : "Set limit"), l ? el("button", {onclick: () => save(0)}, "Remove limit") : null),
    el("p", {className: "note"}, "If you choose Close the app, any work not saved in it is lost. PC Watch acts after about 20 seconds above the limit."));
}

// ---- Clean up ----
const ticked = new Set(); let tickedFor = "", sure = false;
const GROUPS = {"Everyday cleanup": "aqua", "Programming caches": "blue", "Android virtual phones": "green", "Project builds": "orange", "AI models": "violet"};
function drawClean(box) {
  const c = data.clean; if (!c) return;
  if (c.finished && tickedFor !== c.finished) { ticked.clear(); c.targets.filter(t => t.tick && !t.why).forEach(t => ticked.add(t.id)); tickedFor = c.finished; sure = false; }
  const pick = c.targets.filter(t => ticked.has(t.id) && !t.why), size = pick.reduce((n, t) => n + t.size, 0), all = c.targets.filter(t => !t.why).reduce((n, t) => n + t.size, 0);
  const look = focusKey(el("button", {className: c.finished ? "" : "main big", onclick: async () => { said.clean = null; sure = false; await load("clean", {op: "scan"}); }}, c.finished ? "Look again" : "Look for things to clean"), "look");
  const stop = focusKey(el("button", {onclick: () => load("clean", {op: "stop"})}, "Stop"), "stop");
  const r = c.result, parts = [];
  if (c.busy) parts.push(hero("clean", c.busy === "clean" ? "Cleaning…" : "Looking…", c.message, stop));
  else if (!c.finished) parts.push(hero("clean", "Find space to free", "PC Watch looks first and removes nothing. This takes about a minute.", look));
  else parts.push(hero("clean", `${gb(size)} ticked`, `${gb(all)} could be freed in total. Your documents, photos and source code are not in this list.`,
    focusKey(el("button", {className: "main big", disabled: !pick.length || sure, onclick: () => { sure = true; said.clean = null; draw(); }}, "Clean ticked items"), "go"), look));
  if (sure && !c.busy) parts.push(el("div", {className: "saybox check"}, el("strong", {}, `Delete these for good? This frees about ${gb(size)} and cannot be undone.`),
    el("ul", {}, ...pick.map(t => el("li", {}, `${t.name} (${gb(t.size)}). ${t.after} ${t.detail}`))),
    el("div", {className: "rowbtn"}, focusKey(el("button", {className: "danger", disabled: !pick.length, onclick: async () => { sure = false; await load("clean", {op: "clean", ids: pick.map(t => t.id)}); }}, "Yes, delete them"), "yes"), focusKey(el("button", {onclick: () => { sure = false; draw(); }}, "Cancel"), "no"))));
  if (r && !c.busy && !sure) parts.push(el("div", {className: "saybox " + (r.done.length ? "good" : "check"), role: "status"}, el("strong", {}, r.done.length ? `Freed ${gb(r.freed)}.` : "Nothing was removed."), r.notes.length ? el("ul", {}, ...r.notes.map(n => el("li", {}, n))) : null));
  parts.push(sayBox("clean"));
  for (const [g, color] of Object.entries(GROUPS)) {
    const list = c.targets.filter(t => t.group === g).sort((a, b) => b.size - a.size); if (!list.length) continue;
    parts.push(tint(el("div", {className: "panel"}, el("h3", {}, g, el("span", {}, gb(list.reduce((n, t) => n + t.size, 0)))), ...list.map(t => {
      const i = focusKey(el("input", {type: "checkbox", checked: ticked.has(t.id) && !t.why, disabled: !!t.why || !!c.busy, onchange: () => { ticked.has(t.id) ? ticked.delete(t.id) : ticked.add(t.id); sure = false; draw(); }}), t.id);
      return el("label", {className: "row" + (t.why ? " off" : "")}, i, el("div", {}, el("strong", {}, t.name), el("small", {}, `${t.what} ${t.after}${t.changed && g !== "Everyday cleanup" ? ` Last changed ${t.changed}.` : ""}`), t.why || t.detail ? el("small", {className: "warn"}, t.why || t.detail) : null), el("b", {}, gb(t.size)));
    })), color));
  }
  fill(box, parts);
}

// ---- Boost ----
let boosting = false;
async function boostDo(body) { boosting = true; said.boost = null; draw(); await ask("boost", body); boosting = false; await refresh(true); draw(); }
function drawBoost(box) {
  const b = data.boost; if (!b) return;
  const list = sortRows(b.apps.filter(a => state.items[a.id]).map(a => ({...a, x: state.items[a.id]})), a => a.x.ram, -1);
  const ready = list.filter(a => a.chosen && a.x.running && !a.x.window), size = ready.reduce((n, a) => n + a.x.ram, 0);
  const button = (label, main, body, off) => focusKey(el("button", {className: main ? "main big" : "", disabled: boosting || off, onclick: () => boostDo(body)}, label), label);
  fill(box,
    b.on ? hero("boost", "Boost is on", `Closed since ${b.at}: ${b.closed.join(", ")}`, button("Finish and reopen apps", true, {op: "finish", reopen: true}), button("Finish, keep them closed", false, {op: "finish", reopen: false}))
      : hero("boost", ready.length ? `Free about ${gb(size)} of RAM` : "Choose what Boost may close", ready.length ? `Closes ${plural(ready.length, "app")} now: ${ready.map(a => a.x.title).join(", ")}` : "Tick apps below. Boost closes the ticked apps that run in the background, and opens them again when you finish.", button(boosting ? "Working…" : "Boost now", true, {op: "start"}, !ready.length)),
    sayBox("boost"),
    el("p", {className: "note"}, "Apps with an open window are never closed. Closing an app stops its background work, such as syncing, messages or downloads. Windows parts, and apps PC Watch cannot open again, are not listed."),
    tint(el("div", {className: "panel"}, el("h3", {}, "Boost may close"), ...(list.length ? list.map(a => el("label", {className: "row"},
      focusKey(el("input", {type: "checkbox", checked: a.chosen, disabled: boosting, onchange: async e => { await ask("boost", {op: "choose", id: a.id, on: e.target.checked}); draw(); }}), a.id),
      el("div", {}, el("strong", {}, a.x.title), el("small", {}, `${a.x.state}. ${a.x.purpose}`)), el("b", {}, a.x.running ? gb(a.x.ram) : ""))) : [el("div", {className: "empty"}, "No apps to choose right now.")])), "orange"));
}

// ---- Uninstall ----
let appSearch = "", appSort = ["Size", -1], removing = "";
async function appDo(body) { removing = ""; said.uninstall = null; await ask("uninstall", body); draw(); }
function drawUninstall(box) {
  const u = data.uninstall; if (!u) { fill(box, el("p", {className: "note"}, "Reading the list of apps…")); return; }
  const cols = {App: a => a.name, Size: a => a.size, Installed: a => a.date}, [by, way] = appSort, q = appSearch.toLowerCase();
  const rows = sortRows(u.apps.filter(a => (a.name + a.publisher).toLowerCase().includes(q)), cols[by], way);
  const search = focusKey(el("input", {type: "search", placeholder: "Search apps", value: appSearch, oninput: e => { const at = e.target.selectionStart; appSearch = e.target.value; draw(); const f = document.activeElement; if (f.setSelectionRange) f.setSelectionRange(at, at); }}), "appSearch");
  search.setAttribute("aria-label", "Search apps");
  const again = focusKey(el("button", {onclick: () => { said.uninstall = null; load("uninstall"); }}, "Refresh list"), "again");
  fill(box, sayBox("uninstall"),
    u.gone.map(g => tint(el("div", {className: "panel"}, el("h3", {}, `${g.name} is uninstalled`), ...(g.folders.length ? g.folders.map(f => {
      const key = g.id + f.path;
      return el("div", {className: "row off"}, el("span"), el("div", {}, el("strong", {}, "Left behind"), el("small", {className: "path"}, f.path), removing === key ? el("div", {className: "rowbtn"}, el("small", {className: "warn"}, "It may hold your settings, saved work or databases. Open it first if you are not sure."), focusKey(el("button", {className: "danger", onclick: () => appDo({op: "recycle", id: g.id, path: f.path})}, "Yes, move to Recycle Bin"), "yes"), focusKey(el("button", {onclick: () => { removing = ""; draw(); }}, "Cancel"), "no"))
        : el("div", {className: "rowbtn"}, focusKey(el("button", {onclick: () => { removing = key; draw(); }}, "Move to Recycle Bin"), key))), el("b", {}, gb(f.size)));
    }) : [el("div", {className: "empty"}, "No leftover folders with its name were found.")]), el("div", {className: "empty"}, el("button", {onclick: () => appDo({op: "forget", id: g.id})}, "Done with this app"))), "pink")),
    el("p", {className: "note"}, "This opens the app's own uninstaller, and Windows may ask for approval. When you come back and refresh, PC Watch shows folders the app left behind."),
    el("div", {className: "tools"}, search, again, el("button", {onclick: () => appDo({op: "windows"})}, "Open Windows list (Store apps)"), el("span", {className: "path"}, plural(rows.length, "app"))),
    el("div", {className: "wrap"}, el("table", {}, el("thead", {}, el("tr", {}, ...Object.keys(cols).map(c => sortHead(c, by, way, d => { appSort = [c, d]; draw(); }, c !== "App")), el("th", {scope: "col"}, "Actions"))),
      el("tbody", {}, ...rows.map(a => el("tr", {}, el("td", {}, el("strong", {}, a.name), el("div", {className: "path"}, [a.version, a.publisher].filter(Boolean).join(", ")), a.part ? el("span", {className: "tag check"}, "Other apps may need this") : null, a.started ? el("div", {className: "path"}, "Uninstaller was opened. Refresh the list when it has finished.") : null),
        el("td", {className: "num"}, a.size ? gb(a.size) : "Unknown"), el("td", {}, a.date || "Unknown"),
        el("td", {className: "act"}, a.why ? a.why : removing === a.id ? el("div", {}, el("div", {}, `Uninstall ${a.name}?${a.part ? " Other apps may stop working." : ""}`), focusKey(el("button", {className: "danger", onclick: () => appDo({op: "start", id: a.id})}, "Yes, uninstall"), "yes"), focusKey(el("button", {onclick: () => { removing = ""; draw(); }}, "Cancel"), "no"))
          : focusKey(el("button", {className: "danger", onclick: () => { removing = a.id; draw(); }}, "Uninstall"), a.id))))))));
}

// ---- Disk map ----
let mapPath = "", drive = "";
// Squarified treemap: rows of tiles that stay close to square. Returns positions in percent.
function layout(list, width, height) {
  const out = [], total = list.reduce((n, i) => n + i.size, 0); let x = 0, y = 0, w = width, h = height, i = 0;
  const areas = list.map(k => k.size / total * width * height);
  while (i < areas.length) {
    const side = Math.min(w, h); let row = [], sum = 0, worst = Infinity;
    while (i + row.length < areas.length) {
      const a = areas[i + row.length], s = sum + a, t = s / side, now = Math.max(...[...row, a].map(v => Math.max(v / t / t, t * t / v)));
      if (now > worst) break;
      row.push(a); sum = s; worst = now;
    }
    const thick = sum / side; let at = 0;
    for (const a of row) {
      const len = a / thick;
      out.push(w >= h ? [x, y + at, thick, len] : [x + at, y, len, thick]); at += len;
    }
    if (w >= h) { x += thick; w -= thick; } else { y += thick; h -= thick; }
    i += row.length;
  }
  return out;
}
function openMap(path) { mapPath = path; said.map = null; load("map"); }
function drawMap(box) {
  const m = data.map; if (!m) return;
  drive = drive || m.root || m.drives[0];
  const choose = focusKey(el("select", {onchange: e => { drive = e.target.value; }}, ...m.drives.map(d => el("option", {value: d, selected: d === drive}, "Disk " + d.slice(0, 2)))), "drive"); choose.setAttribute("aria-label", "Disk");
  const measure = focusKey(el("button", {className: m.node ? "" : "main big", onclick: () => { mapPath = ""; said.map = null; load("map", {op: "start", path: drive}); }}, m.node ? "Measure again" : "Measure this disk"), "measure");
  const n = m.node, parts = [];
  if (m.running) parts.push(hero("map", "Measuring…", m.message, focusKey(el("button", {onclick: () => load("map", {op: "stop"})}, "Stop"), "stop")));
  else parts.push(hero("map", n ? `${gb(n.size)} in ${n.path}` : "See what fills your disk", n ? m.message : m.message || "PC Watch measures every folder. It only reads, and takes a few minutes on a full disk.", choose, measure));
  parts.push(sayBox("map"));
  if (n) {
    const steps = n.path.split("\\").filter(Boolean);
    parts.push(el("div", {className: "crumbs"}, ...steps.flatMap((s, i) => { const p = i ? steps.slice(0, i + 1).join("\\") : s + "\\"; return [i ? "›" : null, focusKey(el("button", {disabled: i === steps.length - 1, onclick: () => openMap(p)}, s), "crumb" + i)]; })));
    const shown = n.kids.slice(0, 30), rest = n.size - shown.reduce((s, k) => s + k.size, 0), tiles = rest > 0 ? [...shown, {name: "Smaller items", size: rest, other: true}] : shown;
    tiles.sort((a, b) => b.size - a.size);
    const width = Math.max(300, box.clientWidth), height = Math.min(480, innerHeight * .6), area = el("div", {className: "map"});
    layout(tiles, width, height).forEach(([x, y, w, h], i) => {
      const k = tiles[i], b = tint(el("button", {title: `${k.name}: ${gb(k.size)}${k.about ? "\n" + k.about : ""}`, disabled: !!k.other, onclick: () => k.dir ? openMap(k.path) : showFile(k.path)}, ...(w > 60 && h > 40 ? [el("b", {}, k.name), el("span", {}, gb(k.size))] : [])), k.other ? "gray" : k.dir ? "violet" : "orange"); b.classList.toggle("tiny", w <= 60 || h <= 40);
      b.setAttribute("aria-label", `${k.name}, ${gb(k.size)}`); focusKey(b, "tile" + k.path);
      Object.assign(b.style, {left: x / width * 100 + "%", top: y / height * 100 + "%", width: w / width * 100 + "%", height: h / height * 100 + "%"}); area.append(b);
    });
    parts.push(area, el("div", {className: "legend"}, ...[["Folder. Click to look inside", "violet"], ["File. Click to show it in its folder", "orange"], ["Smaller items together", "gray"]].map(([t, c]) => el("span", {}, tint(el("i"), c), t))));
    parts.push(el("div", {className: "wrap"}, el("table", {}, el("thead", {}, el("tr", {}, ...["Name", "What it is", "Size", "Share", ""].map(h => el("th", {scope: "col"}, h)))), el("tbody", {}, ...n.kids.slice(0, 100).map(k => {
      const i = el("i"); i.style.width = k.size / n.size * 100 + "%"; const bar = tint(el("div", {className: "bar"}, i), k.dir ? "violet" : "orange"); bar.style.cssText += ";width:120px;margin-top:8px";
      return el("tr", {}, el("td", {}, k.dir ? focusKey(el("button", {onclick: () => openMap(k.path)}, k.name), "row" + k.path) : el("strong", {}, k.name)), el("td", {}, k.about || (k.dir ? `Folder with ${plural(k.files, "file")}` : "")), el("td", {className: "num"}, gb(k.size)), el("td", {}, bar), el("td", {}, focusKey(el("button", {onclick: () => showFile(k.path)}, "Show in Explorer"), "show" + k.path)));
    })))));
  }
  fill(box, parts);
}
async function showFile(path) { await ask("map", {op: "open", path}); draw(); }

// ---- side menu ----
for (const [title, names] of MENU) {
  if (title) $("tabs").append(el("p", {}, title));
  for (const k of names) { const b = el("button", {onclick: () => go(k)}, icon(k), (TOOLS[k] || TABS[k]).label, el("span", {className: "count", hidden: true})); b.dataset.tab = k; $("tabs").append(b); }
}
draw(); refresh(); setInterval(refresh, 5000);
