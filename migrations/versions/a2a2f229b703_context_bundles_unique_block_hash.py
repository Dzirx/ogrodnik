"""context_bundles_unique_block_hash

Revision ID: a2a2f229b703
Revises: a7f73011bc73
Create Date: 2026-08-09 19:06:45.076361

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a2a2f229b703'
down_revision: Union[str, None] = 'a7f73011bc73'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_context_bundles_source_block_id_context_hash",
        "context_bundles",
        ["source_block_id", "context_hash"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_context_bundles_source_block_id_context_hash", "context_bundles", type_="unique"
    )
