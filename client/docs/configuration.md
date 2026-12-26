# Configuration

Settings are read at startup from `/config.js`: the dev server builds it from `.env`, the nginx image from the container environment. All of them are public.

| Variable           | Default   | Meaning                                    |
| ------------------ | --------- | ------------------------------------------ |
| `APP_API_BASE_URL` | empty     | API origin; empty uses the page origin     |
| `APP_LOG_LEVEL`    | `info`    | `debug`, `info`, `warn`, `error`, `silent` |
| `APP_LOG_FORMAT`   | `console` | `console` or `json`                        |
| `APP_ENABLE_MOCKS` | `false`   | Serve the API from MSW in the browser      |

Container only: `API_UPSTREAM` (default `http://server:8040`) and `NGINX_RESOLVER` (default `127.0.0.11`). Dev server only: `DEV_API_PROXY_TARGET`.

The server accepts only known `Host` names: the image passes the browser's on, so a public name must be in `UYECAT_API_ALLOWED_HOSTS` of the server.
