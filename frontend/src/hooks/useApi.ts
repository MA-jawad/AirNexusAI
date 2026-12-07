import { useEffect, useState } from "react";

export interface ApiState<T> {
  data: T | undefined;
  error: string | undefined;
  loading: boolean;
}

// Loads `load()` whenever `deps` change. While a new request runs the previous data stays,
// so the screen keeps its frame instead of flashing empty.
export function useApi<T>(load: () => Promise<T>, deps: unknown[]): ApiState<T> {
  const [state, setState] = useState<ApiState<T>>({
    data: undefined,
    error: undefined,
    loading: true,
  });
  useEffect(() => {
    let current = true;
    setState((s) => ({ ...s, loading: true }));
    load()
      .then((data) => current && setState({ data, error: undefined, loading: false }))
      .catch(
        (e: unknown) =>
          current && setState((s) => ({ ...s, error: String(e), loading: false })),
      );
    return () => {
      current = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return state;
}
