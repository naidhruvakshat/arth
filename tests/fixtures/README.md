# Test fixtures

## amfi_nav_sample.txt
58 lines copied byte-for-byte (UTF-8, CRLF line endings) from the real AMFI file
`https://www.amfiindia.com/spages/NAVAll.txt` (redirects to `portal.amfiindia.com`),
downloaded 2026-12-04, NAV date 03-Dec-2026. Lines were picked to cover the edge cases
the parser must handle:

- header row, whitespace-only separator lines (`" \r\n"`)
- category headers (`Open Ended Schemes(...)`, `Close Ended Schemes(...)`), incl. a curly apostrophe
- fund-house (AMC) lines
- a category header followed directly by data, with no AMC line (AMC carries over)
- empty `Plan` / `Option` fields (older schemes)
- stale NAV dates (closed or matured schemes still listed with their last NAV)
- NAV of `0.0000` (segregated portfolios)
- ISIN placeholders: `-`, `Redeemed`, a non-ISIN code (`HDFCNIVODG`), a trailing space
- a category header with no blank line before it

Do not reformat this file; pre-commit whitespace hooks skip `tests/fixtures/`.
