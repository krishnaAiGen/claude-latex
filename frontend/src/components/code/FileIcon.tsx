/** A file's icon, by its name. Shared by the explorer, tabs and pickers. */
import { type ReactNode, memo } from "react";

const PY_TOP = "M14.25.18l.9.2.73.26.59.3.45.32.34.34.25.34.16.33.1.3.04.26.02.2-.01.13V8.5l-.05.63-.13.55-.21.46-.26.38-.3.31-.33.25-.35.19-.35.14-.33.1-.3.07-.26.04-.21.02H8.77l-.69.05-.59.14-.5.22-.41.27-.33.32-.27.35-.2.36-.15.37-.1.35-.07.32-.04.27-.02.21v3.06H3.17l-.21-.03-.28-.07-.32-.12-.35-.18-.36-.26-.36-.36-.35-.46-.32-.59-.28-.73-.21-.88-.14-1.05-.05-1.23.06-1.22.16-1.04.24-.87.32-.71.36-.57.4-.44.42-.33.42-.24.4-.16.36-.1.32-.05.24-.01h.16l.06.01h8.16v-.83H6.18l-.01-2.75-.02-.37.05-.34.11-.31.17-.28.25-.26.31-.23.38-.2.44-.18.51-.15.58-.12.64-.1.71-.06.77-.04.84-.02 1.27.05zm-6.3 1.98l-.23.33-.08.41.08.41.23.34.33.22.41.09.41-.09.33-.22.23-.34.08-.41-.08-.41-.23-.33-.33-.22-.41-.09-.41.09z";

const sheet = (color: string, inside: ReactNode) => (
  <>
    <path d="M5 1.5h9.2L20 7.3V21a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 21V3a1.5 1.5 0 0 1 1-1.5z" fill={color} fillOpacity=".2" stroke={color} strokeWidth="1.6" />
    {inside}
  </>
);
const lines = (color: string) => <path d="M8 11h8M8 14.5h8M8 18h5" stroke={color} strokeWidth="1.6" strokeLinecap="round" />;
const word = (text: string, fill: string, y = 17, size = 11) => (
  <text x="12" y={y} fontSize={size} fontWeight="800" fontFamily="Arial, Helvetica, sans-serif" textAnchor="middle" fill={fill}>{text}</text>
);
const badge = (text: string, background: string, ink = "#fff") => (
  <>
    <rect x="1.5" y="1.5" width="21" height="21" rx="4.5" fill={background} />
    {word(text, ink, 16.6, text.length > 2 ? 8.5 : 12.5)}
  </>
);
const shield = (text: string, color: string) => (
  <>
    <path d="M3 1.5h18l-1.7 18.2L12 22.5l-7.3-2.8z" fill={color} />
    {word(text, "#fff", 16.3, 12.5)}
  </>
);
const grid = (color: string) => (
  <>
    <rect x="2" y="3.5" width="20" height="17" rx="2.5" fill={color} fillOpacity=".2" stroke={color} strokeWidth="1.7" />
    <path d="M2 9h20M2 14.7h20M9 3.5v17" stroke={color} strokeWidth="1.5" />
  </>
);
const gear = (color: string) => (
  <>
    <circle cx="12" cy="12" r="6.2" fill="none" stroke={color} strokeWidth="3.4" />
    <path d="M12 1.5v4M12 18.5v4M1.5 12h4M18.5 12h4M4.6 4.6l2.8 2.8M16.6 16.6l2.8 2.8M19.4 4.6l-2.8 2.8M7.4 16.6l-2.8 2.8" stroke={color} strokeWidth="2.8" />
  </>
);

const ICONS = {
  python: (
    <>
      <path d={PY_TOP} fill="#4b8bbe" />
      <path d={PY_TOP} fill="#f2c63c" transform="rotate(180 12 12)" />
    </>
  ),
  react: (
    <g fill="none" stroke="#3fb6d8" strokeWidth="1.5">
      <circle cx="12" cy="12" r="2" fill="#3fb6d8" stroke="none" />
      {[0, 60, 120].map((a) => <ellipse key={a} cx="12" cy="12" rx="10.5" ry="4.1" transform={`rotate(${a} 12 12)`} />)}
    </g>
  ),
  js: badge("JS", "#f0d33a", "#26231a"),
  ts: badge("TS", "#3178c6"),
  html: shield("5", "#e2562d"),
  css: shield("3", "#3b76c9"),
  c: badge("C", "#5c7fc0"),
  cpp: badge("C+", "#3f6fb0"),
  cs: badge("C#", "#8a4fa8"),
  java: badge("Ja", "#d9662f"),
  go: badge("GO", "#21a5c4"),
  rust: badge("Rs", "#c0623a"),
  ruby: badge("Rb", "#c9382f"),
  php: badge("php", "#7378ae"),
  r: badge("R", "#3a76c4"),
  julia: badge("jl", "#8d58b5"),
  swift: badge("Sw", "#ee6a38"),
  kotlin: badge("Kt", "#8a5cf0"),
  matlab: badge("M", "#d0752f"),
  tex: badge("TeX", "#2f9488"),
  bib: badge("Bib", "#8d7a4e"),
  markdown: (
    <>
      <rect x="1" y="4.5" width="22" height="15" rx="2.8" fill="#4a90d9" fillOpacity=".2" stroke="#4a90d9" strokeWidth="1.6" />
      <path d="M5 15.5v-7l3 3.6 3-3.6v7M17 8.5v6.6M14.4 12.8l2.6 2.8 2.6-2.8" fill="none" stroke="#4a90d9" strokeWidth="1.8" strokeLinejoin="round" strokeLinecap="round" />
    </>
  ),
  table: grid("#2fa866"),
  database: (
    <g fill="#5d93c9" fillOpacity=".2" stroke="#5d93c9" strokeWidth="1.7">
      <path d="M4 5.5v13c0 1.7 3.6 3 8 3s8-1.3 8-3v-13" />
      <ellipse cx="12" cy="5.5" rx="8" ry="3" />
      <path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3" fill="none" />
    </g>
  ),
  json: <path d="M9 3C6.5 3 6.500 4.500 6.500 6.500v2C6.500 10.500 5.500 12 3.500 12c2 0 3 1.500 3 3.500v2c0 2 0 3.500 2.500 3.500M15 3c2.500 0 2.500 1.500 2.500 3.500v2c0 2 1 3.500 3 3.500-2 0-3 1.500-3 3.500v2c0 2 0 3.500-2.500 3.500" fill="none" stroke="#dba13a" strokeWidth="2.1" strokeLinecap="round" />,
  notebook: (
    <g fill="#ee7b30">
      <path d="M3.500 10C5 6 8.200 4.500 12 4.500S19 6 20.500 10C18 8.300 15.200 7.600 12 7.600S6 8.300 3.500 10zM3.500 14c1.500 4 4.700 5.500 8.500 5.500s7-1.500 8.500-5.500c-2.500 1.700-5.300 2.400-8.500 2.400S6 15.700 3.500 14z" />
      <circle cx="19.500" cy="3.500" r="1.700" fillOpacity=".7" /><circle cx="4.800" cy="20.300" r="2" fillOpacity=".7" /><circle cx="4.300" cy="4.300" r="1.100" fillOpacity=".7" />
    </g>
  ),
  pdf: sheet("#e0483e", word("PDF", "#e0483e", 18, 8.2)),
  doc: sheet("#3d7bd0", word("W", "#3d7bd0", 18, 9.5)),
  slides: sheet("#d9662f", word("P", "#d9662f", 18, 9.5)),
  image: (
    <>
      <rect x="2" y="3.500" width="20" height="17" rx="3" fill="#a06bd6" fillOpacity=".2" stroke="#a06bd6" strokeWidth="1.700" />
      <circle cx="8" cy="9" r="1.900" fill="#a06bd6" />
      <path d="M3 18l5.500-5.200 3.500 3 4-4.300 5.500 5.300" fill="none" stroke="#a06bd6" strokeWidth="1.800" strokeLinejoin="round" />
    </>
  ),
  audio: <path d="M9 17.500V5l11-2v12.500M9 17.500a3 3 0 1 1-6 0 3 3 0 0 1 6 0zM20 15.500a3 3 0 1 1-6 0 3 3 0 0 1 6 0z" fill="none" stroke="#d65c94" strokeWidth="1.900" strokeLinejoin="round" />,
  video: (
    <>
      <rect x="2" y="4" width="20" height="16" rx="3" fill="#d65c94" fillOpacity=".2" stroke="#d65c94" strokeWidth="1.700" />
      <path d="M10 8.500v7l6-3.500z" fill="#d65c94" />
    </>
  ),
  shell: (
    <>
      <rect x="1.500" y="3.500" width="21" height="17" rx="3" fill="#3fa85f" fillOpacity=".2" stroke="#3fa85f" strokeWidth="1.700" />
      <path d="M6 9l3.500 3L6 15M12.500 15.500H17" fill="none" stroke="#3fa85f" strokeWidth="1.900" strokeLinecap="round" strokeLinejoin="round" />
    </>
  ),
  docker: (
    <g fill="#2f93e0">
      <path d="M1 12.500h18.500c1-1.600.7-3.300.3-4.300 1.300.3 2.200 1.300 2.500 2.300.6 0 1.100.100 1.700.400-.5 1.400-1.800 2.200-3.300 2.200C19 18 15.600 20.500 10.500 20.500 4.500 20.500 1 18 1 12.500z" />
      <path d="M4 9h2.700v2.700H4zM7.300 9H10v2.700H7.300zM10.600 9h2.700v2.700h-2.700zM13.900 9h2.700v2.700h-2.700zM7.300 5.700H10v2.700H7.300zM10.600 5.700h2.700v2.700h-2.700zM10.600 2.400h2.700v2.700h-2.700z" />
    </g>
  ),
  git: (
    <>
      <rect x="4.300" y="4.300" width="15.400" height="15.400" rx="2.400" transform="rotate(45 12 12)" fill="#e5573b" />
      <path d="M9.500 7.500v9M9.500 9.500c0 3 5 1.500 5 5" fill="none" stroke="#fff" strokeWidth="1.600" />
      <g fill="#fff"><circle cx="9.500" cy="7.500" r="1.700" /><circle cx="9.500" cy="16.500" r="1.700" /><circle cx="14.500" cy="14.500" r="1.700" /></g>
    </>
  ),
  npm: badge("npm", "#cb3837"),
  settings: gear("#7f93a8"),
  lock: (
    <>
      <rect x="4" y="10.500" width="16" height="11" rx="2.500" fill="#b08d3c" />
      <path d="M7.500 10.500V7a4.500 4.500 0 0 1 9 0v3.500" fill="none" stroke="#b08d3c" strokeWidth="2.200" />
    </>
  ),
  archive: sheet("#b08d3c", <path d="M11 3v2M13 5v2M11 7v2M13 9v2M11 11v2M10.500 14.500h3v4h-3z" stroke="#b08d3c" strokeWidth="1.600" fill="none" />),
  model: (
    <path d="M12 2l9 5v10l-9 5-9-5V7zM3 7l9 5 9-5M12 12v10" fill="#8a74dc" fillOpacity=".2" stroke="#8a74dc" strokeWidth="1.700" strokeLinejoin="round" />
  ),
  text: sheet("#8a94a0", lines("#8a94a0")),
  other: sheet("#8a94a0", null),
} satisfies Record<string, ReactNode>;

type Icon = keyof typeof ICONS;

const BY_ENDING: Record<string, Icon> = {};
const add = (icon: Icon, endings: string) => { for (const e of endings.split(" ")) BY_ENDING[e] = icon; };
add("python", "py pyi pyw"); add("js", "js mjs cjs"); add("ts", "ts mts cts"); add("react", "jsx tsx");
add("html", "html htm xml vue svelte"); add("css", "css scss sass less"); add("c", "c h"); add("cpp", "cpp cc cxx hpp cu cuh");
add("cs", "cs"); add("java", "java jar"); add("go", "go"); add("rust", "rs"); add("ruby", "rb"); add("php", "php");
add("r", "r rmd"); add("julia", "jl"); add("swift", "swift"); add("kotlin", "kt kts"); add("matlab", "m mat");
add("tex", "tex ltx sty cls"); add("bib", "bib"); add("markdown", "md markdown mdx"); add("table", "csv tsv xlsx xls parquet");
add("database", "sql db sqlite sqlite3"); add("json", "json jsonl json5"); add("notebook", "ipynb"); add("pdf", "pdf");
add("doc", "doc docx"); add("slides", "ppt pptx"); add("image", "png jpg jpeg gif webp svg bmp ico avif tif tiff");
add("audio", "mp3 wav ogg flac m4a"); add("video", "mp4 webm mov"); add("shell", "sh bash zsh fish bat ps1");
add("settings", "yml yaml toml ini cfg conf env editorconfig"); add("lock", "lock pem key"); add("archive", "zip tar gz tgz bz2 xz 7z");
add("model", "pt pth ckpt safetensors onnx pkl pickle npy npz h5 hdf5 joblib"); add("text", "txt log rst");

const BY_NAME: Record<string, Icon> = {
  dockerfile: "docker", ".dockerignore": "docker", "docker-compose.yml": "docker", "compose.yml": "docker",
  ".gitignore": "git", ".gitattributes": "git", ".gitmodules": "git", makefile: "settings",
  "package.json": "npm", "package-lock.json": "npm", "requirements.txt": "python", "pyproject.toml": "python",
  license: "text", readme: "markdown",
};

export function iconName(path: string): Icon {
  const name = (path.split("/").pop() ?? "").toLowerCase();
  return BY_NAME[name] ?? (name.startsWith(".env") ? "settings" : BY_ENDING[name.split(".").pop() ?? ""]) ?? "other";
}

export default memo(function FileIcon({ path, className = "" }: { path: string; className?: string }) {
  const icon = iconName(path);
  return (
    <svg aria-hidden viewBox="0 0 24 24" data-icon={icon} className={`h-[15px] w-[15px] flex-none ${className}`}>
      {ICONS[icon]}
    </svg>
  );
});
