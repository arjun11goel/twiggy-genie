import { type FormEvent, type ReactNode, useEffect, useRef, useState } from "react";

import { api } from "../api";
import type { User } from "../types";
import { ProfileFields } from "./ProfileFields";

function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    if (!dialog.open) dialog.showModal();
  }, []);
  return (
    <dialog ref={ref} onClose={onClose} aria-label={title}>
      <header>
        <h2>{title}</h2>
        <button type="button" onClick={() => ref.current!.close()}>
          Close
        </button>
      </header>
      {children}
    </dialog>
  );
}

export function ProfileDialog(props: { user: User; onSaved: (user: User) => void; onClose: () => void }) {
  const [profile, setProfile] = useState(props.user.profile);
  const [error, setError] = useState("");
  const save = async (event: FormEvent) => {
    event.preventDefault();
    try {
      props.onSaved(await api<User>("/profile", "PUT", profile));
    } catch (e) {
      setError((e as Error).message);
    }
  };
  return (
    <Dialog title="Your profile" onClose={props.onClose}>
      <form onSubmit={save}>
        <ProfileFields value={profile} onChange={setProfile} />
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <button className="primary">Save profile</button>
      </form>
    </Dialog>
  );
}

export function ConnectDialog({ onClose }: { onClose: () => void }) {
  const [token, setToken] = useState("");
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const url = `${location.origin}/mcp`;
  const config = JSON.stringify(
    { mcpServers: { twiggy: { url, headers: { Authorization: `Bearer ${token}` } } } },
    null,
    2,
  );
  const create = () =>
    api<{ token: string }>("/tokens", "POST").then(
      (r) => setToken(r.token),
      (e: Error) => setError(e.message),
    );
  return (
    <Dialog title="Order from another assistant" onClose={onClose}>
      <p>
        Twiggy works in assistants that support MCP. They use the same diet, allergens and budget as this account.
      </p>
      <p>
        Server address: <code>{url}</code>
      </p>
      {token ? (
        <>
          <p>
            These settings work in Cursor and similar apps. Claude Desktop needs a small bridge, described in the project
            README. The token is shown only once.
          </p>
          <pre>{config}</pre>
          <button
            className="primary"
            onClick={() => navigator.clipboard.writeText(config).then(() => setCopied(true))}
          >
            {copied ? "Copied" : "Copy settings"}
          </button>
        </>
      ) : (
        <>
          <p>Creating a new token replaces the one you made before.</p>
          <button className="primary" onClick={create}>
            Create token
          </button>
        </>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </Dialog>
  );
}
