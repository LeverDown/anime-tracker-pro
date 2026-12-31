const SENSITIVE_KEY_PARTS = [
  'password',
  'passwd',
  'token',
  'secret',
  'cookie',
  'authorization',
  'api_key',
  'apikey',
  'internal-api-key',
];

function isSensitiveKey(key: string): boolean {
  const lowered = key.toLowerCase();
  return SENSITIVE_KEY_PARTS.some((part) => lowered.includes(part));
}

function scrubValue(value: unknown, depth = 0): unknown {
  if (depth > 6 || value === null || value === undefined) {
    return value;
  }
  if (Array.isArray(value)) {
    return value.map((item) => scrubValue(item, depth + 1));
  }
  if (typeof value === 'object') {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      out[k] = isSensitiveKey(k) ? '[Filtered]' : scrubValue(v, depth + 1);
    }
    return out;
  }
  return value;
}

export function parseSentrySampleRate(raw: string | undefined, fallback: number): number {
  if (!raw || !raw.trim()) {
    return fallback;
  }
  const parsed = Number(raw);
  if (!Number.isFinite(parsed)) {
    return fallback;
  }
  return Math.max(0, Math.min(1, parsed));
}

export function scrubSentryEvent<T extends Record<string, unknown>>(event: T): T {
  const mutable = event as Record<string, unknown>;

  if (mutable.request && typeof mutable.request === 'object') {
    const req = { ...(mutable.request as Record<string, unknown>) };
    if ('cookies' in req) {
      req.cookies = '[Filtered]';
    }
    if (req.headers && typeof req.headers === 'object') {
      req.headers = scrubValue(req.headers);
    }
    if ('data' in req) {
      req.data = scrubValue(req.data);
    }
    if (typeof req.query_string === 'string') {
      req.query_string = req.query_string.replace(
        /(token|password|secret|key)=([^&\s]+)/gi,
        '$1=[Filtered]'
      );
    }
    mutable.request = req;
  }

  if (mutable.user && typeof mutable.user === 'object') {
    const user = { ...(mutable.user as Record<string, unknown>) };
    delete user.email;
    delete user.ip_address;
    mutable.user = user;
  }

  if ('extra' in mutable) {
    mutable.extra = scrubValue(mutable.extra);
  }

  return event;
}
