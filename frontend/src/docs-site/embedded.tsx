import { createRoot } from "react-dom/client";
import { QueryClientProvider } from "@tanstack/react-query";
import { queryClient } from "../api";
import Docs from "../pages/Docs";

export function mountDocs(container: HTMLElement) {
  createRoot(container).render(
    <QueryClientProvider client={queryClient}>
      <Docs />
    </QueryClientProvider>,
  );
}
