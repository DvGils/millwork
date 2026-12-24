"""millwork: a Python framework for data tools and AI applications."""

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _version

try:
    __version__ = _version("millwork")
except PackageNotFoundError:  # a checkout that is not installed
    __version__ = "0.0.0"

from millwork import auth, context, theme
from millwork.app import DEFAULT_CSP, App, PageDef
from millwork.auth import Forbidden, NotFound, User
from millwork.chat import ChatTurn, Reply, Thread, UIMessage
from millwork.deprecation import MillworkDeprecationWarning
from millwork.files import FileRef, Files, Reject
from millwork.icons import ICONS
from millwork.nodes import Component
from millwork.session import Session
from millwork.signal import Signal
from millwork.tasks import Cancelled, Failed, Step, Task, progress
from millwork.visitors import Visitor

# Importing the ``millwork.session`` submodule bound its name here; ``mw.session()``
# is the function that returns the current session.
session = context.session

__all__ = [
    "App",
    "Cancelled",
    "ChatTurn",
    "Component",
    "DEFAULT_CSP",
    "Failed",
    "FileRef",
    "Forbidden",
    "Files",
    "ICONS",
    "MillworkDeprecationWarning",
    "NotFound",
    "PageDef",
    "Reject",
    "Reply",
    "Session",
    "Signal",
    "Step",
    "Task",
    "Thread",
    "UIMessage",
    "User",
    "Visitor",
    "__version__",
    "auth",
    "theme",
    "progress",
    "session",
]
