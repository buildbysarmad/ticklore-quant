# New Alembic Migration

## Usage
Run `/new-migration` then tell CC what the migration should do.

## Instructions for CC

1. Read the current state of `app/models/` to understand what exists
2. Make any model changes requested
3. Run: `alembic revision --autogenerate -m "p{N}_{description}"`
   where `{N}` is the current phase number and `{description}` is snake_case
4. Review the generated migration file — autogenerate is not always correct:
   - Verify column types match the schema (TIMESTAMPTZ, not TIMESTAMP)
   - Verify indexes are included
   - Verify check constraints are included (autogenerate often misses these)
   - Implement `downgrade()` fully
5. Run `alembic upgrade head` to apply
6. Run `alembic revision --autogenerate` again — output must be empty (no drift)

## Non-Negotiables
- `downgrade()` must be a complete reversal
- Never use `pass` in downgrade
- TIMESTAMPTZ for all datetime columns
- Naming: `p{phase}_{description}` prefix on all migrations
