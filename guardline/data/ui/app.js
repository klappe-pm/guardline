"use strict";

const at = (id) => document.getElementById(id);
let state = null;
let draft = null;

function make(tag, text, name) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (name) node.className = name;
  return node;
}

function title(name) {
  return name.split("-").map((word) => word[0].toUpperCase() + word.slice(1)).join(" ");
}

function count(number, one, many) {
  return `${number} ${number === 1 ? one : many}`;
}

async function ask(path, body) {
  const options = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  let answer;
  try {
    answer = await fetch(path, options);
  } catch {
    throw new Error("Guardline has stopped. Run guardline ui again.");
  }
  const kind = answer.headers.get("Content-Type") || "";
  const value = kind.startsWith("application/json") ? await answer.json() : { error: await answer.text() };
  if (!answer.ok) throw new Error(value.error);
  return value;
}

function choice(type, name, checked, heading, help, changed) {
  const label = make("label", undefined, "choice");
  const input = make("input");
  input.type = type;
  input.name = name;
  input.checked = checked;
  input.addEventListener("change", () => changed(input.checked));
  const words = make("span");
  words.append(make("strong", heading), make("span", help));
  label.append(input, words);
  return label;
}

function excluded() {
  return at("exclude").value.split("\n").map((line) => line.trim()).filter(Boolean);
}

function wanted() {
  return {
    revision: state.revision,
    mode: draft.mode,
    families: [...draft.families].sort(),
    disable: [...draft.disable].sort(),
    exclude: excluded(),
  };
}

function saved() {
  return {
    revision: state.revision,
    mode: state.mode,
    families: state.families.filter((item) => item.on).map((item) => item.name).sort(),
    disable: state.rules.filter((item) => !item.on).map((item) => item.id).sort(),
    exclude: state.exclude,
  };
}

function changed() {
  return state !== null && JSON.stringify(wanted()) !== JSON.stringify(saved());
}

function mark(message) {
  const dirty = changed();
  at("save").disabled = !dirty;
  at("undo").disabled = !dirty;
  at("message").textContent = message ?? (dirty ? "You have changes that are not saved." : "");
}

function flip(set, item, on) {
  if (on) set.add(item);
  else set.delete(item);
  mark();
}

function drawRules() {
  const words = at("find").value.trim().toLowerCase();
  const inFamilies = state.rules.filter((rule) => draft.families.has(rule.family));
  const shown = inFamilies.filter((rule) =>
    `${rule.id} ${rule.family} ${rule.description}`.toLowerCase().includes(words));
  at("rule-count").textContent =
    `${count(shown.length, "rule", "rules")} shown of ${inFamilies.length} in the families that are on`;
  at("rule-list").replaceChildren(...shown.map((rule) => {
    const row = make("li");
    row.append(choice("checkbox", "rule", !draft.disable.has(rule.id), rule.id, rule.description,
      (on) => flip(draft.disable, rule.id, !on)));
    return row;
  }));
}

function draw() {
  at("version").textContent = state.version;
  at("path").textContent = state.path;
  at("file-state").textContent = state.exists ? "Settings file:" : "No settings file yet. Saving creates:";
  const legend = at("modes").querySelector("legend");
  at("modes").replaceChildren(legend, ...state.modes.map((mode) =>
    choice("radio", "mode", mode.name === draft.mode, title(mode.name), mode.help, () => {
      draft.mode = mode.name;
      mark();
    })));
  at("family-list").replaceChildren(...state.families.map((family) => {
    const row = make("li");
    const help = `${family.help} ${count(family.rules, "rule", "rules")}.`;
    row.append(choice("checkbox", "family", draft.families.has(family.name), title(family.name), help, (on) => {
      flip(draft.families, family.name, on);
      drawRules();
    }));
    return row;
  }));
  at("exclude").value = state.exclude.join("\n");
  at("claude-code").textContent = state.claude_code;
  at("pre-commit").textContent = state.pre_commit;
  at("command-missing").hidden = state.command_found;
  drawRules();
}

function show(value, message) {
  state = value;
  draft = {
    mode: state.mode,
    families: new Set(state.families.filter((item) => item.on).map((item) => item.name)),
    disable: new Set(state.rules.filter((item) => !item.on).map((item) => item.id)),
  };
  draw();
  document.querySelector("main").hidden = false;
  at("bar").hidden = false;
  mark(message);
}

function findings(found, clean) {
  if (!found.length) return [make("p", clean)];
  const list = make("ul", undefined, "rows");
  list.append(...found.map((item) => {
    const row = make("li", undefined, "choice");
    const place = item.source && !item.source.startsWith("<") ? `${item.source}, line ${item.line}` : `Line ${item.line}`;
    const words = make("span");
    words.append(make("strong", `${place}: ${item.rule}`), make("span", item.description));
    row.append(words);
    return row;
  }));
  return [list];
}

async function work(button, target, action) {
  button.disabled = true;
  target.replaceChildren(make("p", "Checking."));
  try {
    target.replaceChildren(...await action());
  } catch (error) {
    target.replaceChildren(make("p", error.message));
  }
  button.disabled = false;
}

function tryIt(kind) {
  return async () => {
    const answer = await ask("/api/try", { text: at("sample").value, kind });
    return findings(answer.findings, "Nothing found.");
  };
}

async function checkProject() {
  const answer = await ask("/api/check", {});
  let words = `${count(answer.checked, "file", "files")} checked, ${count(answer.total, "finding", "findings")}.`;
  if (answer.total > answer.findings.length) words += ` The first ${answer.findings.length} are shown.`;
  if (answer.unread) words += ` ${count(answer.unread, "link or unreadable file was", "links or unreadable files were")} not checked.`;
  if (!answer.complete) words += " The project is too large to finish here. Run guardline scan for the rest.";
  return [make("p", words), ...(answer.total ? findings(answer.findings, "") : [])];
}

function close(message) {
  state = null;
  document.querySelector("nav").hidden = true;
  document.querySelector("main").hidden = true;
  at("bar").hidden = true;
  at("closed").textContent = message;
  at("closed").hidden = false;
}

at("find").addEventListener("input", drawRules);
at("exclude").addEventListener("input", () => mark());
at("undo").addEventListener("click", () => show(state, "Changes undone."));
at("save").addEventListener("click", async () => {
  at("save").disabled = true;
  try {
    show(await ask("/api/save", wanted()), "Saved.");
  } catch (error) {
    mark(error.message);
  }
});
at("try-text").addEventListener("click", (event) => work(event.target, at("try-result"), tryIt("text")));
at("try-command").addEventListener("click", (event) => work(event.target, at("try-result"), tryIt("command")));
at("check-project").addEventListener("click", (event) => work(event.target, at("check-result"), checkProject));
at("stop").addEventListener("click", async () => {
  if (changed() && !window.confirm("Stop without saving your changes?")) return;
  try {
    await ask("/api/stop", {});
    close("Guardline has stopped. You can close this page.");
  } catch (error) {
    close(error.message);
  }
});
for (const button of document.querySelectorAll("[data-copy]")) {
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(at(button.dataset.copy).textContent);
      at("message").textContent = "Copied.";
    } catch {
      at("message").textContent = "The browser did not allow the copy. Select the text instead.";
    }
  });
}
window.addEventListener("beforeunload", (event) => {
  if (changed()) event.preventDefault();
});

const links = [...document.querySelectorAll("nav a")];
const watcher = new IntersectionObserver((entries) => {
  const seen = entries.find((entry) => entry.isIntersecting);
  if (!seen) return;
  for (const link of links) {
    if (link.hash === `#${seen.target.id}`) link.setAttribute("aria-current", "true");
    else link.removeAttribute("aria-current");
  }
}, { rootMargin: "-10% 0px -80% 0px" });
for (const section of document.querySelectorAll("section")) watcher.observe(section);

ask("/api/state").then((value) => show(value), (error) => close(error.message));
