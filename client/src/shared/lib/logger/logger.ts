/** Severity of a log entry, in ascending order. */
export type LogLevel = 'debug' | 'info' | 'warn' | 'error';

/** Structured values attached to a log entry. */
export type LogContext = Readonly<Record<string, unknown>>;

/** Application logger; adapters for remote services implement this port. */
export interface Logger {
  debug(message: string, context?: LogContext): void;
  info(message: string, context?: LogContext): void;
  warn(message: string, context?: LogContext): void;
  error(message: string, context?: LogContext): void;
  /** Returns a logger that adds `context` to every entry. */
  child(context: LogContext): Logger;
}

/** Destination for formatted entries; `console` by default. */
export type LogSink = Pick<Console, LogLevel>;

export interface LoggerOptions {
  readonly level: LogLevel | 'silent';
  readonly format: 'console' | 'json';
  readonly sink?: LogSink;
  readonly now?: () => Date;
}

const severity: Record<LogLevel | 'silent', number> = {
  debug: 10,
  info: 20,
  warn: 30,
  error: 40,
  silent: Number.POSITIVE_INFINITY,
};

/** Error fields worth logging: own properties (`status`, `requestId`, ...) and the `cause` chain. */
function serializeError(error: Error): Record<string, unknown> {
  return {
    name: error.name,
    message: error.message,
    stack: error.stack,
    ...Object.fromEntries(Object.entries(error)),
    ...(error.cause === undefined ? {} : { cause: error.cause }),
  };
}

/** Serializes an entry; errors become objects, bigints strings, and repeated objects `[Circular]`. */
function stringifyEntry(entry: Record<string, unknown>): string {
  const seen = new WeakSet<object>();
  return JSON.stringify(entry, (_key, value: unknown) => {
    if (typeof value === 'bigint') {
      return value.toString();
    }
    if (typeof value !== 'object' || value === null) {
      return value;
    }
    if (seen.has(value)) {
      return '[Circular]';
    }
    seen.add(value);
    return value instanceof Error ? serializeError(value) : value;
  });
}

/** Creates a logger that writes entries at or above `level` to `sink`. */
export function createLogger(options: LoggerOptions, bound: LogContext = {}): Logger {
  const { level, format, sink = console, now = () => new Date() } = options;

  const write = (entryLevel: LogLevel, message: string, context: LogContext = {}): void => {
    if (severity[entryLevel] < severity[level]) {
      return;
    }
    const fields = { ...bound, ...context };
    if (format === 'json') {
      const entry = { timestamp: now().toISOString(), level: entryLevel, message };
      let line: string;
      try {
        line = stringifyEntry({ ...entry, ...fields });
      } catch (error) {
        // A throwing `toJSON` must not break the error handling that called the logger.
        line = JSON.stringify({ ...entry, serializationError: String(error) });
      }
      sink[entryLevel](line);
    } else if (Object.keys(fields).length > 0) {
      sink[entryLevel](`[${entryLevel}] ${message}`, fields);
    } else {
      sink[entryLevel](`[${entryLevel}] ${message}`);
    }
  };

  return {
    debug: (message, context) => {
      write('debug', message, context);
    },
    info: (message, context) => {
      write('info', message, context);
    },
    warn: (message, context) => {
      write('warn', message, context);
    },
    error: (message, context) => {
      write('error', message, context);
    },
    child: (context) => createLogger(options, { ...bound, ...context }),
  };
}

/** Creates a logger that discards every entry. */
export function createNoopLogger(): Logger {
  return createLogger({ level: 'silent', format: 'console' });
}
