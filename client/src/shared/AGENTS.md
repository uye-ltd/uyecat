# shared layer

Infrastructure without business knowledge: segments with their own `index.ts`.

| Segment        | Contents                                                                                         |
| -------------- | ------------------------------------------------------------------------------------------------ |
| `api/`         | `createApiClient()`, `ApiError` and the words of errors, `pollAfter`, the generated SDK          |
| `config/`      | Runtime config, application name, sign-in addresses                                              |
| `lib/<name>/`  | `logger`, `navigation` (`AppLink`), `react` (`createRequiredContext`), `theme`, `time` (moments) |
| `ui/`          | Design-system components, listed in `docs/design-system.md`; show a new one on `/_kit`           |
| `mocks/`       | MSW handlers implementing `openapi/openapi.json`, with invented data                             |
| `mock-worker/` | Browser start of MSW, loaded when `APP_ENABLE_MOCKS=true`                                        |

`mocks` is the only segment that names business concepts, as it mirrors the contract. `ui/source-badge` knows the three sources by name.
