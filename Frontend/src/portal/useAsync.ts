import { useCallback, useEffect, useRef, useState } from "react";

/** Loads data for a page: loading/error/empty states and a reload function. */
export function useAsync<T>(load: (signal: AbortSignal) => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const controller = useRef<AbortController | null>(null);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const run = useCallback(load, deps);

  const reload = useCallback(async () => {
    controller.current?.abort();
    const current = new AbortController();
    controller.current = current;
    setLoading(true);
    setError("");
    try {
      const value = await run(current.signal);
      if (!current.signal.aborted) setData(value);
    } catch (caught) {
      if (!current.signal.aborted) setError((caught as Error).message);
    } finally {
      if (!current.signal.aborted) setLoading(false);
    }
  }, [run]);

  useEffect(() => {
    reload();
    return () => controller.current?.abort();
  }, [reload]);

  return { data, error, loading, reload, setData };
}
