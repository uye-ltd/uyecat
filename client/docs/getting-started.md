# Getting started

[mise](https://mise.jdx.dev/) installs the pinned Node.js and pnpm from `mise.toml`.

```bash
mise install
pnpm install
APP_ENABLE_MOCKS=true pnpm dev   # http://127.0.0.1:8041 with invented data, no server
pnpm dev                         # with the server on 127.0.0.1:8040
```

For the server, run `uv run uyecat serve` in `server/` with `UYECAT_API_ENVIRONMENT=development` and `UYECAT_API_DEV_USER=demo` (its database is that of `server/.env`), or `docker compose -f compose.dev.yaml up --build` from the root, which has a database of its own and runs the client too. Sign in with the button: the demo user needs no password.

`DEV_API_PROXY_TARGET` in `client/.env` proxies elsewhere.

## Built images

From the root, `docker compose up --build -d client` serves the built client on http://127.0.0.1:8042 over the server and database of `compose.yaml`. The server refuses every request without Keycloak; for the demo user set `UYECAT_API_ENVIRONMENT=development UYECAT_API_DEV_USER=demo` in the shell.

## Full login

`compose.auth.yaml` runs the images behind uye-gate and a stand-in edge on 127.0.0.1:8043, as a Compose project with a database of its own. It needs, in the shell:

- `UYECAT_AUTH_NETWORK`: the network of a running infra-keycloak stack;
- `UYE_GATE_DIR`: a checkout of uye-gate;
- `UYECAT_CLIENT_SECRET` and `GATE_ENCRYPTION_KEY` (`openssl rand -hex 32` each);
- `UYECAT_AUTH_ISSUER`, when the realm is not `https://auth.uye.rocks/realms/uye`, for example `http://localhost:8016/realms/uye`.

The realm needs the client `uyecat` with that secret, the redirect URI `https://cat.uye.rocks/auth/callback`, the client role `editor` in the claim `roles`, and the audience `uyecat-api`. The gate serves the public host name, so sign in through a client that maps `cat.uye.rocks` to 127.0.0.1:8043.
