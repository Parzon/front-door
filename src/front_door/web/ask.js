// Questions to the door, and the face of the owner.

/** POST JSON to /front-door/NAME: { ok, status, value }. Without a connection the status is 0. */
export async function ask(name, value = {}) {
  try {
    const response = await fetch(`/front-door/${name}`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value), cache: "no-store",
    });
    return { ok: response.ok, status: response.status, value: await response.json() };
  } catch { return { ok: false, status: 0, value: { error: "No connection. Try again." } }; }
}

export const hasKeys = () => Boolean(globalThis.PublicKeyCredential?.parseRequestOptionsFromJSON);

/** Whether this device looks at its owner by itself: Face ID, Touch ID, Windows Hello. */
export const canLook = async () => hasKeys() && PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable().catch(() => false);

/** Log in, or confirm, with Face ID. Resolves like `ask`; status -1 when the owner has closed the question. */
export async function showFace() {
  const question = await ask("passkey/question");
  if (!question.ok) return question;
  let key;
  try {
    key = await navigator.credentials.get({ publicKey: PublicKeyCredential.parseRequestOptionsFromJSON(question.value) });
  } catch { return { ok: false, status: -1, value: { error: "Face ID was not used. Try again, or use the password." } }; }
  return ask("passkey/login", key.toJSON());
}

/** Teach the door the face of this device. Needs a login or a confirmation from the last ten minutes. */
export async function addFace() {
  const question = await ask("passkey/offer");
  if (!question.ok) return question;
  let key;
  try {
    key = await navigator.credentials.create({ publicKey: PublicKeyCredential.parseCreationOptionsFromJSON(question.value) });
  } catch (error) {
    if (error.name === "InvalidStateError") return { ok: true, status: 200, value: {} };      // it is known here already
    return { ok: false, status: -1, value: { error: "Face ID was not set up. You can do it later." } };
  }
  return ask("passkey/add", key.toJSON());
}

/** Whether Face ID was used on this device before. Only decides which button comes first. */
export const remembered = {
  get key() { try { return localStorage.getItem("front-door-key") === "1"; } catch { return false; } },
  set key(is) { try { if (is) localStorage.setItem("front-door-key", "1"); else localStorage.removeItem("front-door-key"); } catch { /* private window */ } },
};
