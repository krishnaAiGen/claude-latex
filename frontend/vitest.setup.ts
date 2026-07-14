import "@testing-library/jest-dom/vitest";
import { vi } from "vitest";

// The editor store imports Sentry and the API client at module load. Neither is
// meaningful in unit tests — stub them globally so any test that touches the
// store doesn't hit the network or a missing Sentry DSN.
vi.mock("@sentry/nextjs", () => ({
  captureException: vi.fn(),
  captureMessage: vi.fn(),
  addBreadcrumb: vi.fn(),
}));

vi.mock("@/lib/api", () => ({
  startReview: vi.fn(),
  getSkills: vi.fn().mockResolvedValue([]),
  setActiveSkill: vi.fn(),
}));
