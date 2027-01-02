"""Retired: minimal draws the gutters, the rounded prompt and the indent of replies itself since 2.0. Remove it with /ext."""

__version__ = "4.0"
__api__ = "3"


def register(minimal):
    minimal.report_problem("widgets/style_pack is retired: minimal draws this look itself since 2.0. Remove it with /ext.")
