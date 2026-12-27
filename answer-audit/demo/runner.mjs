// FL2 creates a new worker on every call, using its own import.meta.url.
// Keep the exact upstream runner in memory so rechecks need no HTTP requests.
import { sha256 } from "./js/check.mjs";

async function moduleURL() {
  if (globalThis.process?.getBuiltinModule) return "./fl2/run.mjs";
  const response = await fetch(new URL("./fl2/run.mjs",import.meta.url));
  const bytes = await response.arrayBuffer();
  if (!response.ok || await sha256(bytes) !== "cecb7b48edf180703a33ae0135e5f6ac5daac3402b30479eb990a18f3c8a1fc6") {
    throw Error("Unexpected FL2 worker script");
  }
  return URL.createObjectURL(new Blob([bytes], {type:"text/javascript"}));
}
let runner;
export async function ask(...args) {
  runner ??= moduleURL().then(url => import(url));
  return (await runner).ask(...args);
}
