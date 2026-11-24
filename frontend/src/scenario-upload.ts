import { api } from "./api";

export function uploadScenario(name: string, content: string) {
  return api<{ config: string }>("/api/control/upload", undefined, {
    name,
    content,
  });
}
