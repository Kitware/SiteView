"""No-op stand-ins for ParaView's server-manager decorators.

QuickView loads these algorithms as ParaView plugins, where ``smproxy`` /
``smproperty`` / ``smdomain`` register server-manager proxies and expose the
``Set*`` methods to the GUI. SiteView runs pure VTK, so here those decorators
are no-ops and the classes are configured directly (call the ``Set*`` methods,
wire with ``SetInputConnection`` / ``Update``).

ParaView's own decorators are not used even when ParaView is installed (e.g. in
an environment shared with QuickView): they replace each class with a function,
which cannot be subclassed (``EAMSurfaceSource(EAMColumnSource)``).
"""
import sys


def print_error(*args):
    print(*args, file=sys.stderr)


def print_warning(*args):
    print(*args, file=sys.stderr)


class _NoOp:
    """No-op stand-in for a server-manager decorator namespace.

    Handles every shape the plugins use: ``@smproxy.filter()``,
    ``@smproxy.source(name=...)``, ``@smproperty.xml("...")``,
    ``@smproperty.input(name=..., port_index=1)``,
    ``@smdomain.datatype(dataTypes=[...])`` and method decorators such as
    ``@smproperty.dataarrayselection(name=...)``.
    """

    def __getattr__(self, _name):
        return self

    def __call__(self, *args, **kwargs):
        # @dec applied directly to a class/function
        if len(args) == 1 and not kwargs and callable(args[0]):
            return args[0]

        # @dec(...) -> return a passthrough decorator
        def _passthrough(obj):
            return obj

        return _passthrough


smproxy = smproperty = smdomain = _NoOp()

__all__ = [
    "print_error",
    "print_warning",
    "smdomain",
    "smproperty",
    "smproxy",
]
