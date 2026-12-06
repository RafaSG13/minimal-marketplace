"""Retired: merged into widgets/changes, install it with /ext. Remove it with /ext."""

__version__ = "1.7"
__api__ = "2.5"


def register(minimal):
    minimal.report_problem(
        "widgets/files_touched is retired: merged into widgets/changes, install it with /ext. Remove it with /ext."
    )
