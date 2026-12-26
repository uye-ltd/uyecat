import { describe, expect, it, vi } from 'vitest';

import { createLogger, createNoopLogger } from '@/shared/lib/logger/logger';
import type { LogSink } from '@/shared/lib/logger/logger';

type SinkMock = ReturnType<typeof vi.fn<(...data: unknown[]) => void>>;

function createSink(): LogSink & Record<keyof LogSink, SinkMock> {
  return {
    debug: vi.fn<(...data: unknown[]) => void>(),
    info: vi.fn<(...data: unknown[]) => void>(),
    warn: vi.fn<(...data: unknown[]) => void>(),
    error: vi.fn<(...data: unknown[]) => void>(),
  };
}

const now = (): Date => new Date('2026-01-02T03:04:05.000Z');

describe('createLogger', () => {
  it('skips entries below the configured level', () => {
    const sink = createSink();
    const logger = createLogger({ level: 'warn', format: 'console', sink });

    logger.debug('hidden');
    logger.info('hidden');
    logger.warn('shown');
    logger.error('shown');

    expect(sink.debug).not.toHaveBeenCalled();
    expect(sink.info).not.toHaveBeenCalled();
    expect(sink.warn).toHaveBeenCalledWith('[warn] shown');
    expect(sink.error).toHaveBeenCalledWith('[error] shown');
  });

  it('passes context as a second argument in console format', () => {
    const sink = createSink();
    createLogger({ level: 'debug', format: 'console', sink }).debug('loaded', { count: 2 });

    expect(sink.debug).toHaveBeenCalledWith('[debug] loaded', { count: 2 });
  });

  it('writes one JSON object per entry and serializes errors', () => {
    const sink = createSink();
    const error = new Error('boom');
    createLogger({ level: 'info', format: 'json', sink, now }).info('failed', { error });

    const entry: unknown = JSON.parse(String(sink.info.mock.calls[0]?.[0]));
    expect(entry).toEqual({
      timestamp: '2026-01-02T03:04:05.000Z',
      level: 'info',
      message: 'failed',
      error: { name: 'Error', message: 'boom', stack: error.stack },
    });
  });

  it('keeps error fields and causes in JSON format', () => {
    const sink = createSink();
    const cause = new TypeError('offline');
    const error = Object.assign(new Error('failed', { cause }), { status: 503 });
    createLogger({ level: 'info', format: 'json', sink, now }).error('request', { error });

    const entry: unknown = JSON.parse(String(sink.error.mock.calls[0]?.[0]));
    expect(entry).toMatchObject({
      error: {
        name: 'Error',
        message: 'failed',
        status: 503,
        cause: { name: 'TypeError', message: 'offline' },
      },
    });
  });

  it('writes circular references and bigints in JSON format', () => {
    const sink = createSink();
    const node: Record<string, unknown> = { id: 1n };
    node['self'] = node;
    createLogger({ level: 'info', format: 'json', sink, now }).info('graph', { node });

    const entry: unknown = JSON.parse(String(sink.info.mock.calls[0]?.[0]));
    expect(entry).toMatchObject({ node: { id: '1', self: '[Circular]' } });
  });

  it('reports values that cannot be serialized instead of throwing', () => {
    const sink = createSink();
    const value = {
      toJSON: () => {
        throw new Error('no JSON');
      },
    };
    createLogger({ level: 'info', format: 'json', sink, now }).info('odd', { value });

    const entry: unknown = JSON.parse(String(sink.info.mock.calls[0]?.[0]));
    expect(entry).toEqual({
      timestamp: '2026-01-02T03:04:05.000Z',
      level: 'info',
      message: 'odd',
      serializationError: 'Error: no JSON',
    });
  });

  it('passes errors unchanged in console format', () => {
    const sink = createSink();
    const error = new Error('boom');
    createLogger({ level: 'error', format: 'console', sink }).error('failed', { error });

    expect(sink.error).toHaveBeenCalledWith('[error] failed', { error });
    expect(sink.error.mock.calls[0]?.[1]).toHaveProperty('error', error);
  });

  it('adds bound context to child loggers', () => {
    const sink = createSink();
    const logger = createLogger({ level: 'info', format: 'console', sink }).child({
      scope: 'schedule',
    });

    logger.child({ id: '1' }).info('opened', { tab: 'all' });

    expect(sink.info).toHaveBeenCalledWith('[info] opened', {
      scope: 'schedule',
      id: '1',
      tab: 'all',
    });
  });

  it('uses console and the current time by default', () => {
    const spy = vi.spyOn(console, 'info').mockImplementation(() => undefined);
    createLogger({ level: 'info', format: 'json' }).info('hello');

    expect(spy).toHaveBeenCalledOnce();
  });
});

describe('createNoopLogger', () => {
  it('discards every entry', () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    createNoopLogger().error('ignored');

    expect(spy).not.toHaveBeenCalled();
  });
});
