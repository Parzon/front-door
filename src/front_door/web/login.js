// The login page. It stands at every address of this host, so "back to where you were" is: load this address again.

import { addFace, ask, canLook, hasKeys, prepare, remembered, showFace } from "./ask.js";
import { globe } from "./globe.js";

const $ = (id) => document.getElementById(id);
const look = globe($("globe"));
const AGAIN = "front-door-again";
let faceFailed = false;

function say(text, state = "ready") {
  $("line").textContent = text;
  $("line").classList.toggle("wrong", state === "wrong");
  look.show(state);
}

function show(id) { for (const part of ["login", "set-up", "offer"]) $(part).hidden = part !== id; }

function goOn() {
  say("Welcome.", "fine");
  location.replace(location.pathname + location.search);
}

/** One step with all buttons off while it runs. */
async function during(text, act) {
  const buttons = [...document.querySelectorAll("button")];
  for (const button of buttons) button.disabled = true;
  say(text, "working");
  try { return await act(); } finally { for (const button of buttons) button.disabled = false; }
}

async function welcome() {
  if (remembered.key || !(await canLook())) { goOn(); return; }
  await prepare("passkey/offer");
  say("");
  show("offer");
}

$("password-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const answer = await during("One moment", () => ask("login", { password: $("password").value }));
  if (answer.ok) {
    $("password").value = "";
    if (faceFailed) remembered.key = false;                              // the key may be gone here: offer a new one
    await welcome();
    return;
  }
  say(answer.status === 401 ? "That did not work. Try again." : answer.value.error, "wrong");
  $("password").value = "";
  $("password").focus();
});

$("face").addEventListener("click", async () => {
  const answer = await during("Look at your phone", showFace);
  if (answer.ok) { remembered.key = true; goOn(); return; }
  faceFailed ||= answer.status === 401;
  say(answer.status === 401 ? "That did not work. Try again, or use the password." : answer.value.error, "wrong");
});

$("set-up-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if ($("new").value !== $("again").value) { say("The two are not the same.", "wrong"); return; }
  const answer = await during("One moment", () => ask("set-up", { code, password: $("new").value }));
  if (!answer.ok) { say(answer.value.error, "wrong"); return; }
  remembered.key = false;
  await welcome();
});

$("add").addEventListener("click", async () => {
  const answer = await during("Look at your phone", addFace);
  if (!answer.ok) { say(answer.value.error, "wrong"); return; }
  remembered.key = true;
  goOn();
});
$("later").addEventListener("click", goOn);

function wasHereJustNow() {
  try {
    const before = Number(sessionStorage.getItem(AGAIN));
    sessionStorage.setItem(AGAIN, String(Date.now()));
    return Date.now() - before < 10_000;
  } catch { return true; }
}

const code = location.hash.startsWith("#set-up=") ? location.hash.slice(8) : "";
if (code) {
  history.replaceState(null, "", location.pathname);                  // a code is not for the history
  say("");
  show("set-up");
} else {
  $("face").hidden = !hasKeys();
  if (await canLook()) $("login").classList.add("has-key");               // Face ID first, the password under it
  else { $("login").append($("face")); $("face").classList.add("quiet"); }
  // A link from another app or page loads this without the cookie, although the owner is inside.
  const { value } = await ask("who");
  if (value.inside && !wasHereJustNow()) goOn();
  else { say(""); show("login"); if (hasKeys()) void prepare("passkey/question"); }
}
