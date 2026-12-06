"""Retired: the running tool and its elapsed time are in minimal's working indicator. Remove it with /ext."""

__version__ = "1.6"
__api__ = "2.5"


def register(minimal):
    minimal.report_problem(
        "widgets/live_activity is retired: the running tool and its elapsed time are in minimal's working indicator. "
        "Remove it with /ext."
    )
