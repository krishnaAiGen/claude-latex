// Kebab-case slugifier shared with the backend (backend/app/utils/slug.py).
// Must stay in sync.

const SLUG_RE = /[^a-z0-9]+/g;
const MAX_LEN = 60;

export function slugify(name: string): string {
  const s = (name || "").toLowerCase().replace(SLUG_RE, "-").replace(/^-+|-+$/g, "");
  return s.slice(0, MAX_LEN).replace(/-+$/, "");
}
