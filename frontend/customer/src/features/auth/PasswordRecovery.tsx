import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { API_BASE_URL } from "@/services/api";

export default function PasswordRecovery() {
  const [params] = useSearchParams();
  const token = params.get("token");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (event: React.FormEvent) => {
    event.preventDefault(); setBusy(true); setMessage("");
    const body = token ? { token, new_password: password } : { email };
    const path = token ? "/auth/reset-password" : "/auth/forgot-password";
    try {
      const response = await fetch(API_BASE_URL + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Recovery request failed");
      setMessage(data.message);
    } catch (error) { setMessage(error instanceof Error ? error.message : "Recovery request failed"); }
    finally { setBusy(false); }
  };
  return <main className="min-h-screen bg-gray-900 flex items-center justify-center p-4"><form onSubmit={submit} className="w-full max-w-md space-y-4 rounded-2xl bg-white/10 p-8 text-white">
    <h1 className="text-2xl font-bold">{token ? "Choose a new password" : "Forgot password"}</h1>
    <p className="text-sm text-gray-300">{token ? "Use at least 8 characters." : "Enter your registered email and we will send recovery instructions."}</p>
    {!token && <input required type="email" value={email} onChange={e => setEmail(e.target.value)} placeholder="Email address" className="w-full rounded-lg bg-white/10 p-3" />}
    {token && <input required minLength={8} type="password" value={password} onChange={e => setPassword(e.target.value)} placeholder="New password" className="w-full rounded-lg bg-white/10 p-3" />}
    <button disabled={busy} className="w-full rounded-lg bg-blue-600 p-3 disabled:opacity-50">{busy ? "Please wait…" : token ? "Reset password" : "Send recovery link"}</button>
    {message && <p role="status" className="text-sm text-gray-200">{message}</p>}
    <Link to="/login" className="block text-center text-sm text-blue-300">Back to sign in</Link>
  </form></main>;
}
