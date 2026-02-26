import React, { useEffect, useMemo, useState } from "react";

type MeResponse = {
  authenticated: boolean;
  username?: string;
};

function base64UrlEncode(buf: ArrayBuffer): string {
  const bytes = new Uint8Array(buf);
  let bin = "";
  for (let i = 0; i < bytes.byteLength; i++) bin += String.fromCharCode(bytes[i]);
  const b64 = btoa(bin);
  return b64.replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function randomUrlSafeString(lenBytes = 32): string {
  const bytes = new Uint8Array(lenBytes);
  crypto.getRandomValues(bytes);
  return base64UrlEncode(bytes.buffer);
}

async function sha256(input: string): Promise<ArrayBuffer> {
  const enc = new TextEncoder().encode(input);
  return crypto.subtle.digest("SHA-256", enc);
}

const ReportPage: React.FC = () => {
  const apiBase = process.env.REACT_APP_API_URL || "http://localhost:8000";
  const keycloakBase = process.env.REACT_APP_KEYCLOAK_URL || "http://localhost:8080";
  const realm = process.env.REACT_APP_KEYCLOAK_REALM || "reports-realm";
  const clientId = process.env.REACT_APP_KEYCLOAK_CLIENT_ID || "reports-frontend";

  const redirectUri = useMemo(() => `${window.location.origin}/auth/callback`, []);

  const [me, setMe] = useState<MeResponse>({ authenticated: false });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function refreshMe() {
    const r = await fetch(`${apiBase}/auth/me`, { credentials: "include" });
    const data = (await r.json()) as MeResponse;
    setMe(data);
  }

  useEffect(() => {
    // handle PKCE callback
    const url = new URL(window.location.href);
    if (url.pathname === "/auth/callback") {
      const code = url.searchParams.get("code");
      const state = url.searchParams.get("state");
      if (!code || !state) {
        setError("Missing code/state");
        return;
      }

      const verifier = sessionStorage.getItem(`pkce_verifier:${state}`);
      if (!verifier) {
        setError("PKCE verifier not found (state mismatch/expired)");
        return;
      }

      (async () => {
        try {
          setLoading(true);
          setError(null);

          const resp = await fetch(`${apiBase}/auth/exchange`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            credentials: "include",
            body: JSON.stringify({
              code,
              code_verifier: verifier,
              redirect_uri: redirectUri
            })
          });

          if (!resp.ok) {
            const txt = await resp.text();
            throw new Error(`auth/exchange failed: ${resp.status} ${txt}`);
          }

          // cleanup
          sessionStorage.removeItem(`pkce_verifier:${state}`);
          // go back to main UI
          window.history.replaceState({}, "", "/");
          await refreshMe();
        } catch (e: any) {
          setError(e?.message || "Auth exchange error");
        } finally {
          setLoading(false);
        }
      })();
    } else {
      refreshMe().catch(() => setMe({ authenticated: false }));
    }
  }, [apiBase, redirectUri]);

  const login = async () => {
    setError(null);

    const state = randomUrlSafeString(16);
    const verifier = randomUrlSafeString(32);
    const challenge = base64UrlEncode(await sha256(verifier));

    sessionStorage.setItem(`pkce_verifier:${state}`, verifier);

    const authUrl =
      `${keycloakBase}/realms/${encodeURIComponent(realm)}/protocol/openid-connect/auth` +
      `?client_id=${encodeURIComponent(clientId)}` +
      `&response_type=code` +
      `&scope=openid` +
      `&redirect_uri=${encodeURIComponent(redirectUri)}` +
      `&state=${encodeURIComponent(state)}` +
      `&code_challenge=${encodeURIComponent(challenge)}` +
      `&code_challenge_method=S256`;

    window.location.href = authUrl;
  };

  const logout = async () => {
    setError(null);
    await fetch(`${apiBase}/auth/logout`, { method: "POST", credentials: "include" });
    await refreshMe();
  };

  const downloadReport = async () => {
    try {
      setLoading(true);
      setError(null);

      const resp = await fetch(`${apiBase}/reports?format=csv`, { credentials: "include" });
      if (resp.status === 401) throw new Error("Not authenticated");
      if (!resp.ok) throw new Error(await resp.text());

      const blob = await resp.blob();
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "bionicpro-report.csv";
      a.click();
      window.URL.revokeObjectURL(url);
    } catch (e: any) {
      setError(e?.message || "Report error");
    } finally {
      setLoading(false);
    }
  };

  if (!me.authenticated) {
    return (
      <div className="flex flex-col items-center justify-center min-h-screen bg-gray-100">
        <button
          onClick={login}
          disabled={loading}
          className="px-4 py-2 bg-blue-500 text-white rounded hover:bg-blue-600"
        >
          {loading ? "Redirecting..." : "Login (PKCE)"}
        </button>
        {error && <div className="mt-4 p-4 bg-red-100 text-red-700 rounded">{error}</div>}
      </div>
    );
  }

  return (
    <div className="flex flex-col items-center justify-center min-h-screen bg-gray-100">
      <div className="p-8 bg-white rounded-lg shadow-md">
        <div className="flex items-center justify-between mb-6">
          <h1 className="text-2xl font-bold">Usage Reports</h1>
          <button onClick={logout} className="px-3 py-1 bg-gray-200 rounded hover:bg-gray-300">
            Logout
          </button>
        </div>

        <button
          onClick={downloadReport}
          disabled={loading}
          className={`px-4 py-2 bg-blue-500 text-white rounded hover:bg-blue-600 ${
            loading ? "opacity-50 cursor-not-allowed" : ""
          }`}
        >
          {loading ? "Generating..." : "Download Report"}
        </button>

        {error && <div className="mt-4 p-4 bg-red-100 text-red-700 rounded">{error}</div>}
      </div>
    </div>
  );
};

export default ReportPage;
