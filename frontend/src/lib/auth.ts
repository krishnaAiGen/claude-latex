export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem("academic_os_token");
}

export function setToken(token: string): void {
  localStorage.setItem("academic_os_token", token);
}

export function clearToken(): void {
  localStorage.removeItem("academic_os_token");
}

export function getStoredUser(): { id: string; email: string; name: string } | null {
  if (typeof window === "undefined") return null;
  const raw = localStorage.getItem("academic_os_user");
  return raw ? JSON.parse(raw) : null;
}

export function setStoredUser(user: { id: string; email: string; name: string }): void {
  localStorage.setItem("academic_os_user", JSON.stringify(user));
}

export function clearStoredUser(): void {
  localStorage.removeItem("academic_os_user");
}
