"""help permissions (#824): every role that read the help pages through session:basic
gets help:read (the Start and Use guides); help:admin (the rest, the API's
description) only admin's wildcards cover.

Revision ID: 5d2e9c41a7b3
Revises: 7c15a5b3d4a1
Create Date: 2026-12-09 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '5d2e9c41a7b3'
down_revision: Union[str, Sequence[str], None] = '7c15a5b3d4a1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Written out, not imported (tests/test_roles.py adds it to the first seed): every
# role holding SESSION gets GRANTED, unless one of its scopes already covers it.
SESSION = 'session:basic'
GRANTED = 'help:read'
COVERING = ('help:read', 'help:*', '*:*')


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(
        "INSERT INTO permissions (scope, role_id) "
        f"SELECT '{GRANTED}', r.id FROM roles r "
        "WHERE EXISTS (SELECT 1 FROM permissions p "
        f"             WHERE p.role_id = r.id AND p.scope = '{SESSION}') "
        "AND NOT EXISTS (SELECT 1 FROM permissions p WHERE p.role_id = r.id "
        f"               AND p.scope IN ({', '.join(repr(s) for s in COVERING)}))"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DELETE FROM permissions WHERE scope IN ('help:read', 'help:admin')")
