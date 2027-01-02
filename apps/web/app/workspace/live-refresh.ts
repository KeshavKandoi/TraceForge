export const refreshIntervals: Record<string, number> = {
  "Trace Explorer": 5000,
  Overview: 15000,
  "Service Map": 30000,
  Integrations: 15000,
};

export function refreshDelay(page: string) {
  return process.env.NEXT_PUBLIC_TELEMETRY_STORAGE_BACKEND === "tinybird"
    ? 1_800_000 : refreshIntervals[page];
}

export class RefreshError extends Error {
  readonly status: number;
  readonly retryAt: number;
  constructor(response: Response, message: string) {
    super(message);
    this.status = response.status;
    const header = response.headers.get("Retry-After");
    this.retryAt = header && /^\d+$/.test(header) ? Date.now() + Number(header) * 1000 :
      header ? Date.parse(header) || 0 : 0;
  }
}

export function liveRefresh(interval: number, request: (signal: AbortSignal) => Promise<void>) {
  let stopped = false;
  let unauthorized = false;
  let failures = 0;
  let retryAt = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let running: AbortController | undefined;

  function schedule(delay: number) {
    clearTimeout(timer);
    if (!stopped && !unauthorized && interval && !document.hidden) {
      timer = setTimeout(run, Math.max(delay, retryAt - Date.now()));
    }
  }

  async function run() {
    if (stopped || running || unauthorized || document.hidden) return;
    const controller = new AbortController();
    running = controller;
    try {
      await request(controller.signal);
      if (!controller.signal.aborted) { failures = 0; retryAt = 0; }
    } catch (error) {
      if (!controller.signal.aborted) {
        failures += 1;
        if (error instanceof RefreshError) {
          unauthorized = error.status === 401;
          retryAt = error.retryAt;
        }
      }
    } finally {
      running = undefined;
      if (controller.signal.aborted && !interval && !stopped && !document.hidden) {
        void run();
      } else {
        schedule(controller.signal.aborted ? 0 : failures
          ? Math.min(Math.max(interval, 60000), interval * 2 ** Math.min(failures, 4)) * (0.85 + Math.random() * .3)
          : interval);
      }
    }
  }

  function visibility() {
    clearTimeout(timer);
    if (document.hidden) running?.abort();
    else if (!running && !unauthorized) {
      if (interval || retryAt > Date.now()) schedule(0);
      else void run();
    }
  }
  document.addEventListener("visibilitychange", visibility);
  void run();
  return () => {
    stopped = true;
    clearTimeout(timer);
    running?.abort();
    document.removeEventListener("visibilitychange", visibility);
  };
}
