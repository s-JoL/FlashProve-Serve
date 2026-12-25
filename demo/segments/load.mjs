// Two ways to give verify() its files. Neither is trusted.

/** For a page. base is the URL of demo/segments/, by default that of this file. */
export const fromWeb = (base = new URL("./", import.meta.url)) => async (path) => {
  const answer = await fetch(new URL(path, base));
  if (answer.status === 404) return null;
  if (!answer.ok) throw Error(`${path}: HTTP ${answer.status}`);
  return new Uint8Array(await answer.arrayBuffer());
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
