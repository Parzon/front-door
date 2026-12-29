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

// A phone shows its Face ID question only right after a touch, and an answer from far away can come too late for that. So
// the question is fetched before the touch. It counts for five minutes; it is fetched anew after two, so that there is time to answer.
const LASTS_MS = 2 * 60_000;
const ready = new Map();

/** Fetch the question for `showFace` ("passkey/question") or `addFace` ("passkey/offer") ahead of the touch. */
export async function prepare(name) {
  const question = await ask(name);
  if (question.ok) ready.set(name, { question, at: Date.now() }); else ready.delete(name);
  return question;
}

function take(name) {
  const { question, at } = ready.get(name) ?? { at: 0 };
  ready.delete(name);
  return Date.now() - at < LASTS_MS ? question : null;
}

/** Log in, or confirm, with Face ID. Resolves like `ask`; status -1 when the owner has closed the question. */
export async function showFace() {
  const question = take("passkey/question") ?? await ask("passkey/question");
  if (!question.ok) return question;
  let key;
  try {
    key = await navigator.credentials.get({ publicKey: PublicKeyCredential.parseRequestOptionsFromJSON(question.value) });
  } catch {
    void prepare("passkey/question");
    return { ok: false, status: -1, value: { error: "Face ID was not used. Try again, or use the password." } };
  }
  const answer = await ask("passkey/login", key.toJSON());
  if (!answer.ok) void prepare("passkey/question");
  return answer;
}

/** Teach the door the face of this device. Needs a login or a confirmation from the last ten minutes. */
export async function addFace() {
  const question = take("passkey/offer") ?? await ask("passkey/offer");
  if (!question.ok) return question;
  let key;
  try {
    key = await navigator.credentials.create({ publicKey: PublicKeyCredential.parseCreationOptionsFromJSON(question.value) });
  } catch (error) {
    if (error.name === "InvalidStateError") return { ok: true, status: 200, value: {} };      // it is known here already
    void prepare("passkey/offer");
    return { ok: false, status: -1, value: { error: "Face ID was not set up. Try again, or do it later." } };
  }
  return ask("passkey/add", key.toJSON());
}

/** Whether Face ID was used on this device before. Only decides whether to offer it after a password. */
export const remembered = {
  get key() { try { return localStorage.getItem("front-door-key") === "1"; } catch { return false; } },
  set key(is) { try { if (is) localStorage.setItem("front-door-key", "1"); else localStorage.removeItem("front-door-key"); } catch { /* private window */ } },
};
