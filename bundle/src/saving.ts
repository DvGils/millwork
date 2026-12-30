// The forms that are being saved, by the name a button outside of one goes by.

import { useSyncExternalStore } from "react";

const saving = new Set<string>();
const listeners = new Set<() => void>();

export function setSaving(form: string, on: boolean) {
  if (saving.has(form) === on) return;
  if (on) saving.add(form);
  else saving.delete(form);
  for (const l of Array.from(listeners)) l();
}

const listen = (l: () => void) => {
  listeners.add(l);
  return () => void listeners.delete(l);
};

export const useSaving = (form: string | null): boolean => useSyncExternalStore(listen, () => form !== null && saving.has(form));
