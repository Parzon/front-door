// For the pages behind the door. An answer with status 403 and the header "X-Front-Door: confirm" means: show the face
// or the password, then ask again.
//
//   const { confirmOwner } = await import("/front-door/confirm.js");
//   if (await confirmOwner()) ...the same request again

import { ask, hasKeys, prepare, showFace } from "./ask.js";

let open = null;

/** Ask the owner to confirm. True when it worked, false when the question was closed. Two calls share one question. */
export function confirmOwner(why = "Please confirm that it is you.") {
  open ??= question(why).finally(() => { open = null; });
  return open;
}

function make(name, values = {}, ...inside) {
  const made = Object.assign(document.createElement(name), values);
  made.append(...inside);
  return made;
}

function question(why) {
  const line = make("p", { textContent: why });
  const face = make("button", { type: "button", textContent: "Use Face ID", hidden: !hasKeys() });
  const password = make("input", { type: "password", name: "password", autocomplete: "current-password", placeholder: "Password", maxLength: 200, required: true });
  password.setAttribute("aria-label", "Password");
  const form = make("form", {}, password, make("button", { type: "submit", className: "quiet", textContent: "Use the password" }));
  const close = make("button", { type: "button", className: "quiet", textContent: "Cancel" });
  const dialog = make("dialog", {}, line, face, form, close);
  const host = document.createElement("div");
  const look = make("link", { rel: "stylesheet", href: "/front-door/confirm.css" });
  host.attachShadow({ mode: "open" }).append(look, dialog);

  return new Promise((resolve) => {
    let isConfirmed = false;
    const attempt = async (act) => {
      face.disabled = true;
      const answer = await act();
      face.disabled = false;
      if (answer.ok) { isConfirmed = true; dialog.close(); return; }
      line.textContent = answer.status === 401 ? "That did not work. Try again." : answer.value.error;
      line.className = "wrong";
    };
    face.addEventListener("click", () => attempt(showFace));
    form.addEventListener("submit", (event) => { event.preventDefault(); void attempt(() => ask("login", { password: password.value })); });
    close.addEventListener("click", () => dialog.close());
    dialog.addEventListener("close", () => { host.remove(); resolve(isConfirmed); });
    for (const kind of ["keydown", "keyup"]) dialog.addEventListener(kind, (event) => event.stopPropagation());   // not a key of the page
    if (hasKeys()) void prepare("passkey/question");
    const show = () => dialog.showModal();                   // with its look: else the buttons move under the finger
    look.addEventListener("load", show, { once: true });
    look.addEventListener("error", show, { once: true });
    document.body.append(host);
  });
}
