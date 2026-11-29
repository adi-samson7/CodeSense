/** Thin client for the shop backend. */
export interface Session {
  accessToken: string;
}

export async function login(username: string, password: string): Promise<Session> {
  const res = await fetch("/api/login", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
  if (!res.ok) throw new Error("Login failed");
  const data = await res.json();
  return { accessToken: data.access_token };
}

export async function getUser(id: number, session: Session) {
  const res = await fetch(`/api/users/${id}`, {
    headers: { Authorization: `Bearer ${session.accessToken}` },
  });
  return res.json();
}
