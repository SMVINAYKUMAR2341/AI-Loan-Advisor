// Call synchronously before React schedules the next render. Keep the set in a
// component ref so it survives re-renders and is never shared across accounts.
export function guardAction<A extends unknown[]>(
  active: Set<string>, key: string | ((...args: NoInfer<A>) => string), action: (...args: A) => Promise<void>,
) {
  return async (...args: A): Promise<void> => {
    const id = typeof key === "string" ? key : key(...args);
    if (active.has(id)) {
      (args[0] as {preventDefault?: () => void} | undefined)?.preventDefault?.();
      return;
    }
    active.add(id);
    try {
      await action(...args);
    } finally {
      active.delete(id);
    }
  };
}

