// The devices that are logged in, and what happened at the door.

import { addFace, ask, canLook, remembered } from "./ask.js";
import { confirmOwner } from "./confirm.js";

const $ = (id) => document.getElementById(id);
const time = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const at = (seconds) => time.format(new Date(seconds * 1000));

function say(text, isWrong = false) {
  $("line").textContent = text;
  $("line").classList.toggle("wrong", isWrong);
}

function item(title, small, button) {
  const words = document.createElement("div");
  const under = document.createElement("small");
  under.textContent = small;
  words.append(title, under);
  const made = document.createElement("li");
  made.append(words, ...(button ? [button] : []));
  return made;
}

async function load() {
  const answer = await ask("devices");
  if (answer.status === 401) { location.reload(); return; }
  if (!answer.ok) { say(answer.value.error, true); return; }
  const { devices, came, tried, keys } = answer.value;
  $("devices").replaceChildren(...devices.map((one) => {
    const small = `Since ${at(one.since)}, last used ${at(one.used)}, from ${one.address}`;
    if (one.is_this) return item(`${one.device} (this one)`, small);
    const button = document.createElement("button");
    button.type = "button";
    button.className = "quiet";
    button.textContent = "Log out";
    button.addEventListener("click", async () => { button.disabled = true; await ask("end", { id: one.id }); await load(); });
    return item(one.device, small, button);
  }));
  for (const [id, events] of [["came", came], ["tried", tried]]) {
    $(id).replaceChildren(...(events.length ? events.map((one) => item(
      `${one.text}${one.times > 1 ? `, ${one.times} times` : ""}`, [at(one.at), one.device, one.address].filter(Boolean).join(", ")))
      : [item("Nothing", "")]));
  }
  $("add").hidden = (keys > 0 && remembered.key) || !(await canLook());
}

$("add").addEventListener("click", async () => {
  let answer = await addFace();
  if (answer.status === 403 && await confirmOwner()) answer = await addFace();
  if (answer.ok) remembered.key = true;
  say(answer.ok ? "Face ID is set up." : answer.value.error, !answer.ok);
  await load();
});
$("leave").addEventListener("click", async () => { await ask("leave"); location.replace("/"); });
$("end-all").addEventListener("click", async () => { await ask("end-all"); location.replace("/"); });
await load();
$("buttons").hidden = false;                                // not before: the list above would push them away under the finger
