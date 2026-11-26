export type TaskDestination =
  "scene" | "results" | "requests" | "trace" | "diagnostics";

const range = ["trial", "from", "to"];
const sceneDisplay = ["scene_metrics", "scene_statistics"];
const requestFilters = [
  "status",
  "session_id",
  "turn_id",
  "selected_turn",
  "offset",
  "page_size",
  "attempt_offset",
];
const fields: Record<TaskDestination, string[]> = {
  scene: [...range, "window", ...sceneDisplay],
  results: [
    ...range,
    "window",
    ...sceneDisplay,
    "result_view",
    "metric_group",
    "load_axis",
    "columns",
    "view",
    "statistics",
  ],
  requests: [...range, ...requestFilters],
  trace: [...range, ...requestFilters, "timeline_page"],
  diagnostics: [...range, "section", "source"],
};

export function taskHref(
  id: string,
  destination: TaskDestination,
  params: URLSearchParams,
  changes: Record<string, string> = {},
) {
  const query = new URLSearchParams();
  for (const [key, value] of params) {
    if (fields[destination].includes(key)) query.append(key, value);
  }
  for (const [key, value] of Object.entries(changes)) {
    if (value) query.set(key, value);
    else query.delete(key);
  }
  if (destination === "scene") query.set("panel", "scene");
  const base = `/runs/${encodeURIComponent(id)}`;
  const path = destination === "scene" ? base : `${base}/${destination}`;
  return query.size ? `${path}?${query}` : path;
}

export function taskScope(params: URLSearchParams) {
  return new URLSearchParams(
    [...params].filter(([key]) =>
      [...range, "window", ...sceneDisplay].includes(key),
    ),
  );
}

export function taskReturnHref(
  pathname: string,
  search: string,
  source: unknown,
) {
  const base = pathname.match(/^\/runs\/[^/]+/)?.[0];
  if (!base || typeof source !== "string") return undefined;
  const [target, query] = source.split("?", 2);
  if (
    target === pathname ||
    ![base, `${base}/results`, `${base}/requests`, `${base}/trace`].includes(
      target,
    )
  )
    return undefined;
  const current = new URLSearchParams(search);
  const previous = new URLSearchParams(query);
  if (range.some((key) => current.get(key) !== previous.get(key))) {
    for (const key of [
      ...range,
      "window",
      "selected_turn",
      "timeline_page",
      "offset",
      "attempt_offset",
    ])
      previous.delete(key);
    for (const key of range) {
      const value = current.get(key);
      if (value) previous.set(key, value);
    }
  }
  return previous.size ? `${target}?${previous}` : target;
}
