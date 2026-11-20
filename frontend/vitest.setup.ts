import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(() => {
  cleanup();
  // The advanced filter keeps the rows a person did not apply (see searchFilterStore.ts): one test's
  // draft must never open the next test's filter.
  try {
    for (const key of Object.keys(window.localStorage)) {
      if (key.startsWith("cv.searchDraft.")) window.localStorage.removeItem(key);
    }
  } catch {
    // No storage in this environment: nothing to clear.
  }
});
