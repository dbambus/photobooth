// Settings page of the photobooth web GUI.
//
// The form is built from what /api/settings describes, which in turn is
// generated from defaults.cfg: a new option there appears here by itself.
// The server checks every value again before it writes the config file.

"use strict";

const $ = (id) => document.getElementById(id);
const form = $("form");
const nav = $("sections");
const statusLine = $("status");
const saveButton = $("save");

// [{ section, field, input, row }]
let controls = [];
let current = null;
let instance = null;

function setStatus(text, isError = false) {
  statusLine.textContent = text;
  statusLine.classList.toggle("error", isError);
}

function label(key) {
  const text = key.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

// -- Building the form -------------------------------------------------------

function makeControl(field, id) {
  if (field.type === "bool") {
    const wrap = document.createElement("span");
    wrap.className = "switch";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.role = "switch";
    input.id = id;
    input.checked = field.value;
    wrap.append(input, document.createElement("span"));
    return [wrap, input];
  }

  if (field.type === "choice") {
    const select = document.createElement("select");
    select.id = id;
    const choices = field.choices.includes(field.value)
      ? field.choices
      : [field.value, ...field.choices]; // keep an unknown value visible
    for (const choice of choices) select.add(new Option(choice, choice));
    select.value = field.value;
    return [select, select];
  }

  const input = document.createElement("input");
  input.id = id;
  if (field.type === "int" || field.type === "float") {
    input.type = "number";
    input.inputMode = field.type === "int" ? "numeric" : "decimal";
    if (field.min !== null) input.min = field.min;
    if (field.max !== null) input.max = field.max;
    input.step = field.step;
  } else if (field.type === "password") {
    input.type = "password";
    input.autocomplete = "new-password";
    input.placeholder = field.is_set ? "unverändert" : "nicht gesetzt";
  } else {
    input.type = "text";
    input.spellcheck = false;
    if (field.type === "intlist") input.placeholder = "z.B. 2,3";
  }
  input.value = field.value;
  return [input, input];
}

function valueOf(control) {
  return control.field.type === "bool" ? control.input.checked : control.input.value;
}

function setValue(control, value) {
  if (control.field.type === "bool") control.input.checked = value;
  else control.input.value = value;
  update(control);
}

function isDefault(control) {
  const value = valueOf(control);
  if (control.field.type === "int" || control.field.type === "float") {
    return Number(value) === Number(control.field.default) && value !== "";
  }
  return value === control.field.default;
}

function update(control) {
  if (control.reset) control.reset.hidden = isDefault(control);
  control.row.classList.remove("invalid");
  control.message.hidden = true;
}

function build(sections) {
  controls = [];
  form.replaceChildren();
  nav.replaceChildren();

  for (const section of sections) {
    const fieldset = document.createElement("fieldset");
    fieldset.dataset.section = section.name;
    const legend = document.createElement("legend");
    legend.textContent = section.title;
    fieldset.append(legend);

    for (const field of section.fields) {
      const id = `f-${section.name}-${field.key}`;
      const row = document.createElement("div");
      row.className = "field";

      const name = document.createElement("label");
      name.htmlFor = id;
      name.textContent = label(field.key);

      const description = document.createElement("p");
      description.className = "description";
      description.textContent = field.description;

      const [element, input] = makeControl(field, id);
      element.classList.add("control");
      if (field.description) {
        description.id = `${id}-description`;
        input.setAttribute("aria-describedby", description.id);
      }

      const message = document.createElement("p");
      message.className = "message";
      message.hidden = true;

      const control = { section: section.name, field, input, row, message, reset: null };

      if (field.type !== "password") {
        const reset = document.createElement("button");
        reset.type = "button";
        reset.className = "reset";
        reset.textContent = "↺";
        reset.title = `Auf Standard zurücksetzen (${field.type === "bool" ? (field.default ? "an" : "aus") : field.default || "leer"})`;
        reset.setAttribute("aria-label", `${label(field.key)}: ${reset.title}`);
        reset.addEventListener("click", () => setValue(control, field.default));
        control.reset = reset;
        row.append(name, element, reset, description, message);
      } else {
        const spacer = document.createElement("span");
        spacer.className = "reset";
        row.append(name, element, spacer, description, message);
      }

      input.addEventListener("input", () => update(control));
      input.addEventListener("change", () => update(control));
      controls.push(control);
      fieldset.append(row);
      update(control);
    }

    form.append(fieldset);

    const button = document.createElement("button");
    button.type = "button";
    button.dataset.section = section.name;
    const title = document.createElement("span");
    title.textContent = section.title;
    const badge = document.createElement("span");
    badge.className = "badge";
    button.append(title, badge);
    button.addEventListener("click", () => select(section.name));
    nav.append(button);
  }

  select(sections[0] && sections[0].name);
}

function select(name) {
  current = name;
  for (const fieldset of form.querySelectorAll("fieldset")) {
    fieldset.hidden = fieldset.dataset.section !== name;
  }
  for (const button of nav.querySelectorAll("button")) {
    button.setAttribute("aria-current", String(button.dataset.section === name));
  }
  form.scrollTop = 0;
}

// -- Talking to the server ---------------------------------------------------

function collect() {
  const values = {};
  for (const control of controls) {
    const value = valueOf(control);
    if (control.field.type === "password" && value === "") continue;
    (values[control.section] ||= {})[control.field.key] = value;
  }
  return values;
}

function showErrors(errors) {
  for (const badge of nav.querySelectorAll(".badge")) badge.textContent = "";
  let first = null;

  for (const control of controls) {
    const message = errors[`${control.section}.${control.field.key}`];
    if (!message) continue;
    control.row.classList.add("invalid");
    control.message.textContent = message;
    control.message.hidden = false;
    nav.querySelector(`button[data-section="${control.section}"] .badge`).textContent = "!";
    first ||= control;
  }

  if (first) {
    select(first.section);
    first.input.focus();
  }
}

async function load() {
  setStatus("Lade …");
  let response;
  try {
    response = await fetch("/api/settings", { cache: "no-store" });
  } catch {
    setStatus("Keine Verbindung zum Photobooth.", true);
    return;
  }
  if (!response.ok) {
    setStatus((await response.text()) || `Fehler ${response.status}`, true);
    saveButton.disabled = true;
    return;
  }

  const data = await response.json();
  instance = data.instance;
  build(data.sections);
  saveButton.disabled = !data.editable;
  setStatus(data.editable ? "" : "Speichern geht nur, solange der Startbildschirm angezeigt wird.");
}

async function save(event) {
  event.preventDefault();
  // Enter in a text field must not restart the photobooth by accident.
  if (event.submitter !== saveButton) return;
  saveButton.disabled = true;
  setStatus("Speichere …");

  let response;
  try {
    response = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(collect()),
    });
  } catch {
    setStatus("Keine Verbindung zum Photobooth.", true);
    saveButton.disabled = false;
    return;
  }

  const data = await response.json().catch(() => ({}));
  if (response.ok) {
    setStatus("Gespeichert. Der Photobooth startet neu …");
    await restarted();
    location.assign("/");
    return;
  }

  saveButton.disabled = false;
  if (data.errors) {
    showErrors(data.errors);
    setStatus("Bitte die markierten Werte korrigieren.", true);
  } else {
    setStatus(data.error || `Fehler ${response.status}`, true);
  }
}

// Waits until the photobooth answers again after the restart. Going back to
// the start page any earlier would show the browser's own error page, from
// which a browser in kiosk mode does not come back by itself.
async function restarted() {
  const deadline = Date.now() + 60000;
  while (Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 500));
    try {
      const response = await fetch("/api/settings", { cache: "no-store" });
      if (response.ok && (await response.json()).instance !== instance) return;
    } catch {
      // Still down.
    }
  }
}

form.addEventListener("submit", save);

$("defaults").addEventListener("click", () => {
  for (const control of controls) {
    if (control.section === current && control.field.type !== "password") {
      setValue(control, control.field.default);
    }
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") location.assign("/");
});

load();
