import { setupServer } from 'msw/node';

/** MSW server shared by all tests; add handlers per test with `server.use(...)`. */
export const server = setupServer();
