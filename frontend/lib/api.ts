// Keep browser requests same-origin so the HttpOnly session cookie is sent
// consistently. next.config.ts proxies this path to the backend.
export const API = (process.env.NEXT_PUBLIC_API_URL || "/api/v1").replace(/\/+$/, "");
// The backend health route is at the service root, outside the /api/v1 prefix.
// Absolute API URLs can probe the service directly; relative URLs use the
// same-origin Next rewrite configured for /health.
export const API_HEALTH = /^https?:\/\//i.test(API)
  ? new URL("/health", API).toString()
  : "/health";

export async function apiFetch(input: string, init: RequestInit = {}): Promise<Response> {
  const response = await fetch(input, { ...init, credentials: "include" });
  const base = typeof window === "undefined" ? "http://localhost" : window.location.origin;
  const path = new URL(input, base).pathname;
  const publicAuthFailure = path.endsWith("/auth/login") || path.endsWith("/auth/register");
  if (response.status === 401 && !publicAuthFailure && typeof window !== "undefined") {
    window.dispatchEvent(new Event("restaurantai:unauthorized"));
  }
  return response;
}

export async function readApiError(response: Response, fallback: string): Promise<Error> {
  let payload: unknown;
  try {
    payload = JSON.parse(await response.text());
  } catch {
    return new Error(`${fallback} (HTTP ${response.status}).`);
  }

  if (payload && typeof payload === "object" && "detail" in payload) {
    const detail = (payload as { detail?: unknown }).detail;
    if (typeof detail === "string") return new Error(detail);
    if (detail && typeof detail === "object") {
      const message = (detail as { message?: unknown }).message;
      if (typeof message === "string") return new Error(message);
      if (Array.isArray(detail) && typeof detail[0]?.msg === "string") return new Error(detail[0].msg);
    }
  }
  return new Error(`${fallback} (HTTP ${response.status}).`);
}

export async function readApiJson<T>(response: Response, fallback: string): Promise<T> {
  try {
    return JSON.parse(await response.text()) as T;
  } catch {
    throw new Error(`${fallback} The server returned an unreadable response (HTTP ${response.status}).`);
  }
}
