// Author: Animesh Kumar Dubey
import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

document.body.innerHTML = '<div id="root"></div>';
// Vitest runs without globals, so Testing Library cannot unmount between tests by itself.
afterEach(() => cleanup());
