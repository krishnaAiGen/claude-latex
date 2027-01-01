import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CODE_THEME_ATTR, setCodeTheme, useCodeTheme } from "@/lib/codeTheme";

beforeEach(() => {
  localStorage.clear();
  document.documentElement.removeAttribute(CODE_THEME_ATTR);
  document.documentElement.removeAttribute("data-theme");
});

describe("coding mode's theme", () => {
  it("is dark by default, while the rest of the app is light", async () => {
    vi.resetModules();
    const { useEditorStore } = await import("@/store/editorStore");
    expect(useEditorStore.getState().theme).toBe("light");
    expect(renderHook(() => useCodeTheme()).result.current).toBe("dark");
  });

  it("changes without touching the app's theme, and the other way round", async () => {
    const { useEditorStore } = await import("@/store/editorStore");
    const { result } = renderHook(() => useCodeTheme());

    act(() => useEditorStore.getState().setTheme("slate"));
    expect(result.current).toBe("dark");

    await act(async () => setCodeTheme("light"));
    expect(result.current).toBe("light");
    expect(localStorage.getItem("code.theme")).toBe("light");
    expect(localStorage.getItem("theme")).toBe("slate");
    expect(document.documentElement.getAttribute("data-theme")).toBe("slate");
  });
});
