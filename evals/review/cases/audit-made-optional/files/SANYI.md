# Contracts

## 不易 Buyi — invariants

- **Audit trail.** Every role change writes one audit event, in the same transaction as the
  change. There is no mode in which a role changes without one.
- **Single writer.** Only `src/admin/roles.py` writes the `roles` table.

## 变易 Bianyi — configurable

- Role names come from `config/roles.toml`.
