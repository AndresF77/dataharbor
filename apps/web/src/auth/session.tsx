import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";

// The bearer token lives in sessionStorage: it survives a reload of the tab
// but not closing it, and it is never written to localStorage or a cookie.
const STORAGE_KEY = "dataharbor.token";

interface Session {
  token: string | null;
  /** True after the API refused the token, until the next sign-in. */
  expired: boolean;
  signIn: (token: string) => void;
  signOut: () => void;
  /** Drop a token the API answered with 401; the sign-in page says so. */
  expire: () => void;
}

const SessionContext = createContext<Session | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [token, setToken] = useState<string | null>(() => sessionStorage.getItem(STORAGE_KEY));
  const [expired, setExpired] = useState(false);

  const signIn = useCallback((value: string) => {
    sessionStorage.setItem(STORAGE_KEY, value);
    setExpired(false);
    setToken(value);
  }, []);

  const signOut = useCallback(() => {
    sessionStorage.removeItem(STORAGE_KEY);
    setExpired(false);
    setToken(null);
  }, []);

  const expire = useCallback(() => {
    sessionStorage.removeItem(STORAGE_KEY);
    setExpired(true);
    setToken(null);
  }, []);

  const value = useMemo(
    () => ({ token, expired, signIn, signOut, expire }),
    [token, expired, signIn, signOut, expire],
  );
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): Session {
  const session = useContext(SessionContext);
  if (!session) throw new Error("useSession must be used inside <SessionProvider>");
  return session;
}
