import { useState } from "react";

import { useAuth } from "../auth/AuthContext";
import { PERSON_PATTERN } from "../lib/format";

export interface Actor {
  /** Who acts. Login on: the logged-in user (the API uses the token anyway). Login off: the name typed here. */
  name: string;
  setName: (value: string) => void;
  fromLogin: boolean;
  valid: boolean;
}

export function useActor(): Actor {
  const { authRequired, user } = useAuth();
  const [typed, setTyped] = useState("");
  const fromLogin = authRequired && user !== null;
  const name = fromLogin ? user.username : typed.trim();
  return { name, setName: setTyped, fromLogin, valid: PERSON_PATTERN.test(name) };
}

/** Login off: asks for a name (2 to 60 characters). Login on: shows who acts. */
export function ActorField({ actor }: { actor: Actor }) {
  if (actor.fromLogin) return <p className="muted small">Acting as {actor.name}</p>;
  return (
    <label className="inline">
      Your name
      <input value={actor.name} onChange={(e) => actor.setName(e.target.value)} placeholder="for example alice" maxLength={60} />
    </label>
  );
}