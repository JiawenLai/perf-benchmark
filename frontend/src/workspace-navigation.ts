/** Restore only an internal task-list location supplied by a working page. */
export function runListReturn(params: URLSearchParams): string {
  const destination = params.get("return_to");
  if (!destination || !/^\/runs(?:\?|$)/.test(destination)) return "/runs";
  const url = new URL(destination, "https://workbench.invalid");
  return url.pathname === "/runs" && !url.hash
    ? url.pathname + url.search
    : "/runs";
}
