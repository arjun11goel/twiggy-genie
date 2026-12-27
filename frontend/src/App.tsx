import { useEffect, useState } from "react";

import { ApiError, api } from "./api";
import { AuthPage } from "./components/AuthPage";
import { Workspace } from "./components/Workspace";
import type { User } from "./types";

export function App() {
  const [user, setUser] = useState<User | null | undefined>(undefined);
  const [problem, setProblem] = useState("");

  useEffect(() => {
    api<User>("/me").then(setUser, (e) => {
      if (e instanceof ApiError && e.status === 401) setUser(null);
      else setProblem("Twiggy cannot be reached. Check your connection and reload the page.");
    });
  }, []);

  if (problem) return <p className="splash">{problem}</p>;
  if (user === undefined) return <p className="splash">Opening Twiggy</p>;
  if (!user) return <AuthPage onLogin={setUser} />;
  return <Workspace key={user.id} user={user} onUser={setUser} />;
}
