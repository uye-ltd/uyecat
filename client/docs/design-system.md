# Design system

Direction "Matrix": dense tables, hairline borders, flat boxes, one accent. Light and dark follow the system until the theme key is used.

## Rules

- Tokens (`src/app/styles/tokens.css`) are the only source of colors, spacing, radii, type and weights; Stylelint refuses raw values.
- IBM Plex Sans for text, IBM Plex Sans Condensed for headings of columns, numbers, buttons and the rail.
- A state is said in words; color and glyph only repeat it. Text meets WCAG AA in both themes.
- Every control has an accessible name and a visible focus. Animations stop with reduced motion.
- Breakpoints: 62.5rem (the rail lies down, one column), 31.25rem (phone). On a phone or a coarse pointer controls are 44px high.

## Components (`shared/ui`)

| Component                                        | What it is                                                     |
| ------------------------------------------------ | -------------------------------------------------------------- |
| `Button`, `ButtonLink`                           | `primary` (one per view), `secondary`, `danger`, `quiet`; `sm` |
| `TextField`, `Select`, `MultiSelect`             | Boxed, or `appearance="sentence"` for the job sentence         |
| `TextArea`                                       | Several lines of text                                          |
| `Combobox`                                       | Suggestions searched as the text is typed                      |
| `Checkbox`, `RadioGroup`                         | Choices in sight                                               |
| `Dialog`, `ConfirmDialog`                        | Short forms, `wide` ones, a bottom `sheet`; a question first   |
| `Tabs`                                           | Views of one object; the chosen one can be held by the caller  |
| `Panel`                                          | A box with a heading: every block of a page                    |
| `DataTable`                                      | The matrix of rows; `numeric`, `sorted`, `optional` columns    |
| `LoadMore`                                       | The key that reads the next page of a list                     |
| `SearchField`                                    | The search box of a list, reported after a pause in typing     |
| `Cover`                                          | A cover in a box of a fixed size, or the box saying it is none |
| `SourceBadge`, `sourceName`                      | A source by name                                               |
| `CompletenessMark`                               | ● complete, ◐ partial, ○ not loaded, – not found               |
| `Status`                                         | A state in words with its glyph                                |
| `ProgressBar`, `TickMeter`                       | Progress of a step (hatched while waiting); spend of a ceiling |
| `useToast`                                       | A short message about what happened                            |
| `EmptyState`, `ErrorState`, `Spinner`            | Nothing, a failure, loading                                    |
| `QueryView`                                      | A query: loading, failed, or what it gives, marked when old    |
| `CenteredScreen`, `VisuallyHidden`, `UiProvider` | Screens without the frame; hidden text; toasts and CSP         |

`pnpm dev` shows them at `/_kit`.
