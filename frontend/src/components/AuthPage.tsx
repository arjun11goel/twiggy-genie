import { type FormEvent, useState } from "react";

import { api } from "../api";
import type { User } from "../types";
import { Logo } from "./Marks";
import { EMPTY_PROFILE, ProfileFields } from "./ProfileFields";

export function AuthPage({ onLogin }: { onLogin: (user: User) => void }) {
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [profile, setProfile] = useState(EMPTY_PROFILE);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const send = async (path: string, body: unknown) => {
    setBusy(true);
    setError("");
    try {
      onLogin(await api<User>(path, "POST", body));
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = Object.fromEntries(new FormData(event.currentTarget));
    const { name, email, password } = form;
    if (mode === "login") send("/auth/login", { email, password });
    else send("/auth/signup", { ...profile, name, email, password });
  };

  const signup = mode === "signup";
  return (
    <div className="auth">
      <section className="auth-intro">
        <Logo />
        <h1>Say what you feel like eating.</h1>
        <div className="sample" aria-label="Example conversation">
          <p className="bubble user">Something spicy under ₹300 in 30 minutes, no peanuts</p>
          <p className="bubble">
            Kadai Paneer from Dosa Co, ₹272, about 29 minutes. No peanuts in it. Shall I place this order?
          </p>
          <p className="bubble user">Haan, kar do</p>
        </div>
        <p>Genie sticks to your diet and allergies, and never orders until you say yes.</p>
      </section>
      <main className="auth-form">
        <form onSubmit={submit}>
          <h2>{signup ? "Create your account" : "Log in"}</h2>
          {signup && (
            <label>
              Name
              <input name="name" required maxLength={80} autoComplete="name" />
            </label>
          )}
          <label>
            Email
            <input name="email" type="email" required autoComplete="email" />
          </label>
          <label>
            Password
            <input
              name="password"
              type="password"
              required
              minLength={signup ? 8 : undefined}
              autoComplete={signup ? "new-password" : "current-password"}
            />
            {signup && <small>At least 8 characters</small>}
          </label>
          {signup && <ProfileFields value={profile} onChange={setProfile} />}
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          <button className="primary" disabled={busy}>
            {signup ? "Create account" : "Log in"}
          </button>
          {!signup && (
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                send("/auth/login", { email: "demo.veg@example.com", password: "twiggy-demo-2026" })
              }
            >
              Try the demo account
            </button>
          )}
          <p className="switch">
            {signup ? "Already have an account? " : "New to Twiggy? "}
            <button
              type="button"
              className="link"
              onClick={() => {
                setMode(signup ? "login" : "signup");
                setError("");
              }}
            >
              {signup ? "Log in" : "Create an account"}
            </button>
          </p>
        </form>
      </main>
    </div>
  );
}
