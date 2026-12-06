"""Retired: merged into widgets/agent_monitor, install it with /ext. Remove it with /ext."""

__version__ = "1.6"
__api__ = "2.5"


def register(minimal):
    minimal.report_problem(
        "widgets/tool_timeline is retired: merged into widgets/agent_monitor, install it with /ext. Remove it with /ext."
    )
