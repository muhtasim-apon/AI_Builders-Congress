"""voice agent: allow the `area_alerts` action on voice_turns (plan.md P3, DECISIONS D-045)

Revision ID: 0006
Revises: 0005

A separate migration because 0005 is already on `main` (PR #57) and may have been applied.
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

ACTIONS_OLD = "('ask','advise','not_sure','escalate','out_of_scope')"
ACTIONS_NEW = "('ask','advise','not_sure','escalate','out_of_scope','area_alerts')"


def _set_check(actions: str) -> str:
    return (
        "ALTER TABLE voice_turns DROP CONSTRAINT voice_turns_action_check;\n"
        "ALTER TABLE voice_turns ADD CONSTRAINT voice_turns_action_check\n"
        f"  CHECK (action IS NULL OR action IN {actions});"
    )


UPGRADE_SQL = _set_check(ACTIONS_NEW)

# Rows using the new value cannot satisfy the old CHECK; delete them as the worker in system
# context (the table has FORCE RLS, so the migrator alone would silently delete nothing).
DOWNGRADE_SQL = (
    "SET LOCAL ROLE cg_worker;\n"
    "SELECT set_config('app.role', 'system', true);\n"
    "DELETE FROM voice_turns WHERE action = 'area_alerts';\n"
    "RESET ROLE;\n" + _set_check(ACTIONS_OLD)
)


def upgrade() -> None:
    op.execute(UPGRADE_SQL)


def downgrade() -> None:
    op.execute(DOWNGRADE_SQL)
