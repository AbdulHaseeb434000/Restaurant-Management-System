"use client";

import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api, getToken, setToken } from "./api";
import { setCurrency } from "./format";
import type { AppSettings, Role, User } from "./types";

interface AuthState {
  user: User | null;
  settings: AppSettings | null;
  loading: boolean;
  login: (username: string, password: string) => Promise<User>;
  logout: () => void;
  refreshSettings: () => Promise<void>;
  hasRole: (...roles: Role[]) => boolean;
  /** true if the user's role has any of these permissions (admin: always) */
  can: (...permissions: string[]) => boolean;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [loading, setLoading] = useState(true);

  const refreshSettings = useCallback(async () => {
    const s = await api.get<AppSettings>("/settings");
    setCurrency(s.currency);
    setSettings(s);
  }, []);

  useEffect(() => {
    if (!getToken()) {
      setLoading(false);
      return;
    }
    Promise.all([api.get<User>("/auth/me"), refreshSettings()])
      .then(([u]) => setUser(u))
      .catch(() => setToken(null))
      .finally(() => setLoading(false));
  }, [refreshSettings]);

  const login = useCallback(
    async (username: string, password: string) => {
      const body = new URLSearchParams({ username, password });
      const res = await api.post<{ access_token: string; user: User }>("/auth/login", body);
      setToken(res.access_token);
      await refreshSettings();
      setUser(res.user);
      return res.user;
    },
    [refreshSettings],
  );

  const logout = useCallback(() => {
    setToken(null);
    setUser(null);
    window.location.href = "/login";
  }, []);

  const hasRole = useCallback(
    (...roles: Role[]) => !!user && (user.role === "admin" || roles.includes(user.role)),
    [user],
  );

  const can = useCallback(
    (...perms: string[]) => !!user && (user.role === "admin" || perms.some((p) => user.permissions?.includes(p))),
    [user],
  );

  return (
    <AuthContext.Provider value={{ user, settings, loading, login, logout, refreshSettings, hasRole, can }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}

/** Default landing page per role; a role added on Roles & Permissions goes by its permissions */
export function homeFor(role: Role, permissions: string[] = []): string {
  switch (role) {
    case "kitchen":
      return "/kitchen";
    case "storekeeper":
      return "/inventory/stock";
    case "waiter":
      return "/tables";
    case "cashier":
      return "/pos";
    case "admin":
    case "manager":
      return "/";
  }
  const has = (p: string) => permissions.includes(p);
  if (has("dashboard.view")) return "/";
  if (has("orders.payment")) return "/pos";
  if (has("orders.take")) return "/tables";
  if (has("kitchen.view")) return "/kitchen";
  if (has("inventory.view") || has("inventory.manage")) return "/inventory/stock";
  if (has("reports.view")) return "/reports";
  return "/staff/time-clock";
}
