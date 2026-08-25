"""Exporters. Each takes a :class:`amber_flame.profile.Report` and writes bytes.

Four formats, because they answer different questions:

``speedscope``  the interchange format the flamegraph ecosystem reads. Open it at
                speedscope.app or in any tool that speaks it. This is the one to
                produce if you are going to look at the data in something else.
``chrome``      the Trace Event Format that ``about://tracing`` and Perfetto
                read. Useful when the Amber profile is one lane in a larger
                timeline that also has your application's spans in it.
``svg``         a standalone flamegraph. No JavaScript, no server, no upload --
                it renders in a browser, in a Markdown preview, and in a pull
                request. This is the one to paste into an issue.
``html``        the same flamegraph with hover, zoom and a hot-list table, in one
                self-contained file.
"""

from .chrome import write_chrome
from .html import write_html
from .speedscope import write_speedscope
from .svg import write_svg

__all__ = ["write_speedscope", "write_chrome", "write_svg", "write_html"]
