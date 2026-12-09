import { useSyncExternalStore } from "react";

export type Route =
  | { name: "builder" }
  | { name: "settings"; group: string }
  | { name: "runs" }
  | { name: "run"; id: string }
  | { name: "storage" };

export function parseRoute(hash: string): Route {
  const parts = hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  if (parts[0] === "runs" && parts[1])
    return { name: "run", id: decodeURIComponent(parts[1]) };
  if (parts[0] === "runs") return { name: "runs" };
  if (parts[0] === "storage") return { name: "storage" };
  if (parts[0] === "settings")
    return { name: "settings", group: parts[1] ?? "population" };
  return { name: "builder" };
}

export function href(route: Route): string {
  switch (route.name) {
    case "run":
      return `#/runs/${encodeURIComponent(route.id)}`;
    case "runs":
      return "#/runs";
    case "storage":
      return "#/storage";
    case "settings":
      return `#/settings/${route.group}`;
    default:
      return "#/";
  }
}

export function navigate(route: Route) {
  const target = href(route);
  if (window.location.hash !== target) window.location.hash = target;
  window.scrollTo({ top: 0 });
}

function subscribe(callback: () => void) {
  window.addEventListener("hashchange", callback);
  return () => window.removeEventListener("hashchange", callback);
}

export function useRoute(): Route {
  const hash = useSyncExternalStore(
    subscribe,
    () => window.location.hash,
    () => "",
  );
  return parseRoute(hash);
}
