"""Retired: /help lists key bindings since minimal 0.11. Remove it with /ext."""

__version__ = "3.0"
__api__ = "2.5"


def register(minimal):
    minimal.report_problem("help_overlay is retired: /help lists key bindings since minimal 0.11. Remove it with /ext.")
