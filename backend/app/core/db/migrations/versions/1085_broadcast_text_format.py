from typing import Final, Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "1085"
down_revision: Union[str, None] = "1084"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_FORMAT: Final[sa.Enum] = sa.Enum("HTML", "MARKDOWN", name="broadcasttextformat")


def upgrade() -> None:
    _FORMAT.create(op.get_bind())
    op.add_column(
        "broadcasts", sa.Column("text_format", _FORMAT, server_default="HTML", nullable=False)
    )


def downgrade() -> None:
    op.drop_column("broadcasts", "text_format")
    _FORMAT.drop(op.get_bind())
