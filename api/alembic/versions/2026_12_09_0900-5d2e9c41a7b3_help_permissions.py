"""help permissions (#824): every role and identity that read the help pages through
session:basic (or a wildcard covering it) gets help:read (the Start and Use guides);
help:admin (the rest, the API's description) only admin's wildcards cover.

Revision ID: 5d2e9c41a7b3
Revises: 7c15a5b3d4a1
Create Date: 2026-12-09 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '5d2e9c41a7b3'
down_revision: Union[str, Sequence[str], None] = '7c15a5b3d4a1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Written out, not imported (tests/test_roles.py runs it): every role and every
# identity holding a scope that covers SESSION (it read the help pages through it)
# gets GRANTED, unless one of its scopes already covers that.
SESSION = ('session:basic', 'session:*', '*:basic', '*:*')
GRANTED = 'help:read'
COVERING = ('help:read', 'help:*', '*:read', '*:*')


def upgrade() -> None:
    """Upgrade schema."""
    # Bound, not written into the SQL: ``:basic`` in a literal would be a parameter.
    for holder, table in (('role_id', 'roles'), ('identity_id', 'identities')):
        op.execute(
            sa.text(
                f"INSERT INTO permissions (scope, {holder}) "
                f"SELECT :granted, h.id FROM {table} h "
                "WHERE EXISTS (SELECT 1 FROM permissions p "
                f"             WHERE p.{holder} = h.id AND p.scope IN :session) "
                f"AND NOT EXISTS (SELECT 1 FROM permissions p WHERE p.{holder} = h.id "
                "                AND p.scope IN :covering)"
            ).bindparams(
                sa.bindparam('granted', GRANTED),
                sa.bindparam('session', list(SESSION), expanding=True),
                sa.bindparam('covering', list(COVERING), expanding=True),
            )
        )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DELETE FROM permissions WHERE scope IN ('help:read', 'help:admin')")
