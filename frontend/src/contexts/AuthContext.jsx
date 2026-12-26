import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import {
  getCurrentUser,
  login as loginRequest,
  signup as signupRequest,
} from "../services/authService";
import { TOKEN_STORAGE_KEY } from "../services/api";

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [token, setToken] = useState(() => sessionStorage.getItem(TOKEN_STORAGE_KEY));
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(Boolean(token));

  const clearSession = useCallback(() => {
    sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    setToken(null);
    setUser(null);
    setLoading(false);
  }, []);

  useEffect(() => {
    const handleExpiredSession = () => clearSession();
    window.addEventListener("twiggy:session-expired", handleExpiredSession);
    return () => window.removeEventListener("twiggy:session-expired", handleExpiredSession);
  }, [clearSession]);

  useEffect(() => {
    if (!token) {
      setLoading(false);
      setUser(null);
      return undefined;
    }

    let active = true;
    setLoading(true);
    getCurrentUser()
      .then((currentUser) => {
        if (active) setUser(currentUser);
      })
      .catch(() => {
        if (active) setUser(null);
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [token]);

  const establishSession = useCallback((response) => {
    sessionStorage.setItem(TOKEN_STORAGE_KEY, response.access_token);
    setToken(response.access_token);
    setUser(response.user);
  }, []);

  const login = useCallback(async (credentials) => {
    const response = await loginRequest(credentials);
    establishSession(response);
    return response.user;
  }, [establishSession]);

  const signup = useCallback(async (payload) => {
    const response = await signupRequest(payload);
    establishSession(response);
    return response.user;
  }, [establishSession]);

  const value = useMemo(
    () => ({
      token,
      user,
      loading,
      isAuthenticated: Boolean(token && user),
      login,
      signup,
      logout: clearSession,
      setUser,
    }),
    [token, user, loading, login, signup, clearSession],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside AuthProvider.");
  return context;
}
