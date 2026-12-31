import { expect, it } from "vitest";

import { cleanPath, isInside, modelName, movedPath, toProjectPath } from "@/lib/codePaths";

it("cleans typed paths and refuses unusable ones", () => {
  expect(cleanPath(" /src//a.py ")).toBe("src/a.py");
  for (const bad of ["", " / ", "../x", "a/../../b", ".git/config"]) expect(() => cleanPath(bad)).toThrow();
});

it("maps the agent's absolute paths onto the project", () => {
  expect(toProjectPath("/workspace/src/a.py", [])).toBe("src/a.py");
  expect(toProjectPath("/x/y/src/a.py", [{ path: "a.py" }, { path: "src/a.py" }])).toBe("src/a.py");
  expect(toProjectPath("./a.py", [])).toBe("a.py");
});

it("follows renames of a file or a folder above it, not of lookalikes", () => {
  expect(movedPath("src/a.py", "src", "lib")).toBe("lib/a.py");
  expect(movedPath("src2/a.py", "src", "lib")).toBe("src2/a.py");
  expect(isInside("src2/a.py", "src")).toBe(false);
});

it("names models for people", () => {
  expect(modelName("deepseek/deepseek-v4-flash-0731")).toBe("DeepSeek V4 Flash");
});
