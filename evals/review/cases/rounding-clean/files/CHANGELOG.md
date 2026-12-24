# Changelog

## Unreleased

- pricing: `to_cents` names its rounding mode (`ROUND_HALF_UP`) instead of relying on the
  decimal context. No behaviour change.
- pricing: `invoice_total` accepts any iterable of lines, not only a list.

## 2.3.0

- pricing: tax is computed on the net total of the invoice, not line by line.
