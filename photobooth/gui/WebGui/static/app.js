// Photobooth web GUI.
//
// The page only shows what the server says and reports what the guest did.
// Timers and the decision what comes next live on the server, so reloading
// this page at any moment is harmless.

"use strict";

const MESSAGES = {
  connecting: "Verbinde …",
  starting: "Die Fotobox startet …",
  processing: "Dein Foto wird fertig …",
  shutdown: "Wird beendet …",
  restarting: "Starte neu …",
};

// Labels of postprocess offers come from the server's gettext, which may
// still be the English original.
const LABELS = { Print: "Drucken" };

const $ = (id) => document.getElementById(id);
const screens = new Map(
  [...document.querySelectorAll(".screen")].map((el) => [el.dataset.screen, el])
);

let socket = null;
let view = { screen: "wait", message: "connecting" };
let countdownTimer = null;
let previewUrl = null;
const sounds = {};

// -- Connection ----------------------------------------------------------

function connect(delay = 0) {
  setTimeout(() => {
    const url = (location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws";
    socket = new WebSocket(url);
    socket.binaryType = "blob";

    socket.onopen = () => {
      $("offline").hidden = true;
      delay = 0;
    };
    socket.onmessage = (event) => {
      if (typeof event.data === "string") {
        show(JSON.parse(event.data));
      } else {
        showPreview(event.data);
      }
    };
    socket.onclose = () => {
      $("offline").hidden = false;
      // Back off up to 5 s; the server comes back after a restart.
      connect(Math.min(Math.max(delay * 2, 250), 5000));
    };
  }, delay);
}

function send(action) {
  if (socket && socket.readyState === WebSocket.OPEN) {
    socket.send(JSON.stringify({ action }));
  }
}

// -- Views ---------------------------------------------------------------

function show(next) {
  const changed = next.screen !== view.screen;
  view = next;

  document.body.classList.toggle("hide-cursor", Boolean(view.hideCursor));
  clearInterval(countdownTimer);

  const render = RENDER[view.screen];
  if (render) render(view);

  if (changed) {
    for (const [name, el] of screens) el.classList.toggle("active", name === view.screen);
  }
}

const RENDER = {
  wait(v) {
    $("wait-message").textContent = MESSAGES[v.message] || v.message || "";
  },

  welcome() {},

  idle(v) {
    $("boomerang-button").hidden = !v.boomerang;
  },

  greeter(v) {
    $("greeter-kicker").textContent = v.boomerang ? "Bereit für den Boomerang?" : "Mach dich bereit!";
    const total = v.num_x * v.num_y - v.skip.length;
    $("greeter-caption").textContent =
      total > 1 ? `Es gibt ${total} Fotos – tippen zum Loslegen` : "Tippen zum Loslegen";

    const grid = $("greeter-grid");
    grid.style.gridTemplateColumns = `repeat(${v.num_x}, auto)`;
    grid.replaceChildren(
      ...Array.from({ length: v.num_x * v.num_y }, (_, i) => {
        const cell = document.createElement("span");
        if (v.skip.includes(i + 1)) cell.className = "skip";
        return cell;
      })
    );
    runBar($("greeter-bar"), v.seconds, v.elapsed);
  },

  countdown(v) {
    $("countdown-badge").textContent = v.total > 1 ? `Foto ${v.num_picture} von ${v.total}` : "";

    const number = $("countdown-number");
    const ring = $("ring-fill");
    const elapsed = v.elapsed || 0;
    let left = Math.ceil(v.seconds - elapsed);
    let first = true;
    const tick = () => {
      // Like the Qt GUI: a beep whenever a full second has passed.
      if (!first) play("beep", v.sound);
      first = false;
      number.textContent = left > 0 ? left : "";
      number.classList.remove("tick");
      void number.offsetWidth; // restart the animation
      number.classList.add("tick");
      left -= 1;
    };
    tick();
    countdownTimer = setInterval(() => {
      if (left <= 0) {
        number.textContent = "";
        play("shutter", v.sound);
        clearInterval(countdownTimer);
        return;
      }
      tick();
    }, 1000);

    // The ring empties smoothly over the whole countdown.
    const done = Math.min(elapsed / v.seconds, 1);
    ring.style.transition = "none";
    ring.style.strokeDashoffset = String(339.3 * done);
    void ring.getBoundingClientRect();
    ring.style.transition = `stroke-dashoffset ${Math.max(v.seconds - elapsed, 0)}s linear`;
    ring.style.strokeDashoffset = "339.3";
  },

  capture(v) {
    $("capture-kicker").textContent = v.boomerang ? "Und Action!" : "Bitte lächeln!";
    $("capture-caption").textContent = v.total > 1 ? `Foto ${v.num_picture} von ${v.total}` : "";
    if (!v.elapsed) flash();
    runBar($("capture-bar"), v.expected, v.elapsed);
  },

  review(v) {
    $("review-picture").src = v.picture;
    runBar($("review-bar"), v.seconds, v.elapsed);
  },

  postprocess(v) {
    $("postprocess-picture").src = v.picture;
    $("postprocess-question").textContent = `${LABELS[v.label] || v.label}?`;
    drainBar($("postprocess-bar"), v.seconds, v.elapsed);
  },

  error(v) {
    $("error-origin").textContent = "Hoppla!";
    $("error-message").textContent = `${v.origin}: ${v.message}`;
  },
};

// Fill a time bar over `seconds`, of which `elapsed` have already passed
// (only set when the page connects in the middle of a view).
function runBar(fill, seconds, elapsed = 0) {
  const done = seconds > 0 ? Math.min(elapsed / seconds, 1) : 1;
  fill.style.transition = "none";
  fill.style.width = `${done * 100}%`;
  void fill.offsetWidth;
  fill.style.transition = `width ${Math.max(seconds - elapsed, 0)}s linear`;
  fill.style.width = "100%";
}

// Empty a time bar from full over `seconds` (a timeout running out).
function drainBar(fill, seconds, elapsed = 0) {
  const left = seconds > 0 ? Math.max(1 - elapsed / seconds, 0) : 0;
  fill.style.transition = "none";
  fill.style.width = `${left * 100}%`;
  void fill.offsetWidth;
  fill.style.transition = `width ${Math.max(seconds - elapsed, 0)}s linear`;
  fill.style.width = "0";
}

// Play a countdown sound; `sound` is null when sounds are switched off.
// The kiosk browser runs with --autoplay-policy=no-user-gesture-required;
// in a normal browser the first key press unlocks audio as well.
function play(name, sound) {
  if (!sound) return;
  if (!sounds[name]) sounds[name] = new Audio(`/sound/${name}.wav`);
  const audio = sounds[name];
  audio.volume = Math.min(Math.max(sound.volume, 0), 1);
  audio.currentTime = 0;
  audio.play().catch(() => {});
}

function flash() {
  const el = $("flash");
  el.classList.remove("fire");
  void el.offsetWidth;
  el.classList.add("fire");
}

function showPreview(blob) {
  if (view.screen !== "countdown") return;
  const img = $("preview");
  const url = URL.createObjectURL(blob);
  img.onload = () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = url;
  };
  img.src = url;
}

// -- Input ---------------------------------------------------------------

document.addEventListener("keydown", (event) => {
  if (event.repeat) return;

  // The KB2040 trigger button sends Shift+Space, which is Space as well.
  // Deliberately only "trigger": a bouncing button must not also skip the
  // greeter. Skipping it is left to a tap on the screen.
  if (event.code === "Space") {
    event.preventDefault();
    send("trigger");
  } else if (event.code === "KeyB") {
    send("triggerVideo");
  } else if (event.code === "Escape") {
    send("escape");
  } else if (event.code === "Enter" && view.screen === "welcome") {
    send("start");
  }
});

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-action]");
  if (button) {
    send(button.dataset.action);
    return;
  }
  // A tap anywhere on some screens counts as well.
  const tap = event.target.closest("[data-tap]");
  if (tap && tap.classList.contains("active")) send(tap.dataset.tap);
});

// No context menu on long press on a touch screen.
document.addEventListener("contextmenu", (event) => event.preventDefault());

show(view);
connect();
