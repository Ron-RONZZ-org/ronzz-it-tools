"""Failure types for wikitext-view.

Every failure is raised with a specific type and reported to the user; nothing
is swallowed or downgraded to a log line.
"""


class WikitextViewError(Exception):
    """Base class for every failure the viewer reports."""


class WikiUnreachable(WikitextViewError):
    """The wiki API could not be reached, timed out, or returned HTTP 5xx."""


class ParseRejected(WikitextViewError):
    """MediaWiki's action=parse returned an error for this text."""


class PathEscape(WikitextViewError):
    """The requested path resolves outside the requested root."""


class UnknownPage(WikitextViewError):
    """No such .wiki file under the requested root."""


class PortUnavailable(WikitextViewError):
    """The listen port is owned by something else."""
