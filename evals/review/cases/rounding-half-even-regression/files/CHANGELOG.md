# Changelog

## Unreleased

- pricing: `to_cents` uses the built-in `round` instead of spelling out the quantize call. No
  behaviour change.
- pricing: `invoice_total` accepts any iterable of lines, not only a list.

## 2.3.0

- pricing: tax is computed on the net total of the invoice, not line by line.
