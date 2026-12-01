"""encerra sessoes sem email verificado

Revision ID: aad3d171965c
Revises: 9d487bf4ecae
Create Date: 2026-12-01 22:35:13.284909

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'aad3d171965c'
down_revision: Union[str, Sequence[str], None] = '9d487bf4ecae'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        DELETE FROM sessao
        WHERE id_usuario IN (
            SELECT id_usuario FROM usuario WHERE email_verificado_em IS NULL
        )
        """
    )


def downgrade() -> None:
    pass
