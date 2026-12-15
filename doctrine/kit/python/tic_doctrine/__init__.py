"""The Intelligence Company doctrine kit: shared vocabularies, feed contract v2,
likelihood and confidence modules, the tradecraft linter, source health checks and the history log (tic-history/1).

Standard library only, Python 3.12 or later.
"""

__version__ = "0.6.37"
CONTRACT = "tic-feed/2"
CONTRACT_REV = "2.1"     # additive revision of tic-feed/2 (18 Nov 2026, D1); stated in the feed header
CONTRACT_REV_LATEST = "2.2"  # kit 0.6.24: a feed that states it is held to the fields every feed sends
STRICT_REVS = ("2.1", "2.2")  # revisions whose stated rules are errors, not notices
