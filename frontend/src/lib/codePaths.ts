/** Path helpers for code mode. Project paths are relative, "/"-separated. */

/** Turn what someone typed into a project path, or explain why it isn't one. */
export function cleanPath(raw: string): string {
  const parts = raw.trim().split("/").map((p) => p.trim()).filter((p) => p && p !== ".");
  if (!parts.length) throw new Error("Enter a name.");
  if (parts.includes("..")) throw new Error("The name can't contain “..”.");
  if (parts[0] === ".git") throw new Error("“.git” is managed for you and can't be changed here.");
  return parts.join("/");
}

/**
 * The project path for a path the agent used.
 *
 * The agent often names files absolutely ("/workspace/src/a.py"); opening one
 * of those as if it were relative looks for a "workspace" folder that is not
 * there.
 */
export function toProjectPath(path: string, known: { path: string }[]): string {
  if (!path.startsWith("/")) return path.replace(/^\.\//, "");
  const match = known
    .filter((f) => path.endsWith(`/${f.path}`))
    .sort((a, b) => b.path.length - a.path.length)[0];
  return match?.path ?? path.replace(/^\/workspace\//, "").replace(/^\/+/, "");
}

export const parentDir = (path: string): string => path.split("/").slice(0, -1).join("/");

/** Where `path` ends up when `from` (it, or a folder above it) becomes `to`. */
export function movedPath(path: string, from: string, to: string): string {
  if (path === from) return to;
  return path.startsWith(`${from}/`) ? to + path.slice(from.length) : path;
}

export const isInside = (path: string, dir: string): boolean =>
  path === dir || path.startsWith(`${dir}/`);

/** "deepseek/deepseek-v4-flash-0731" → "DeepSeek V4 Flash". */
export function modelName(id: string): string {
  const special: Record<string, string> = { deepseek: "DeepSeek", glm: "GLM", mimo: "MiMo" };
  return (id.split("/").pop() ?? id)
    .split("-")
    .filter((w) => !/^\d{4,}$/.test(w) && w !== "preview")
    .map((w) => special[w] ?? w[0].toUpperCase() + w.slice(1))
    .join(" ");
}
