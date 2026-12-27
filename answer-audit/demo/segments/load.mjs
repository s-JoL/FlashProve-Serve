// Two ways to give verify() its files. Neither is trusted.

/** For a page. base is the URL of demo/segments/, by default that of this file. */
export const fromWeb = (base = new URL("./", import.meta.url)) => async (path) => {
// Retry transient transport failures only. The verifier checks every returned byte as usual.
  const url = new URL(path, base);
  for (let attempt = 0; ; attempt++) {
    let answer;
    try {
      answer = await fetch(new URL(path, base));
      if (answer.status === 404) return null;
      if (answer.ok) return new Uint8Array(await answer.arrayBuffer());
    } catch (err) {
      if (attempt >= 3 || url.protocol === "file:" || !(err instanceof TypeError)) throw err;
    }
    if (answer && !answer.ok) {
      if (attempt >= 3 || ![408, 429, 500, 502, 503, 504].includes(answer.status)) {
        throw Error(`${path}: HTTP ${answer.status}`);
      }
      await answer.body?.cancel();
    }
    await new Promise(resolve => setTimeout(resolve, 400 * 2 ** attempt));
  }
};

/** For Node. proof is the folder with views.json, hidden.plonk and fl2/, by default demo/segments/proof. */
export function fromDisk(proof) {
  return async (path) => {
    const [{ readFile }, { join }] = await Promise.all([import("node:fs/promises"), import("node:path")]);
    const place = proof && path.startsWith("proof/") ? join(proof, path.slice("proof/".length)) : new URL(path, import.meta.url);
    try {
      return new Uint8Array(await readFile(place));
    } catch (why) {
      if (why.code === "ENOENT") return null;
      throw why;
    }
  };
}
