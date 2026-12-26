# Testing

| Kind    | Location         | Runner                                                     |
| ------- | ---------------- | ---------------------------------------------------------- |
| Unit    | `tests/unit/`    | Vitest, happy-dom, MSW                                     |
| Scripts | `tests/scripts/` | Vitest                                                     |
| E2E     | `tests/e2e/`     | Playwright against the production build, API mocked by MSW |

`pnpm test` requires 90% coverage. E2E runs on desktop and phone sizes and checks WCAG with axe; `E2E_BASE_URL` points it at a running container started with `APP_ENABLE_MOCKS=true`. `kit.spec.ts` checks the component samples on the dev server and is skipped then.
