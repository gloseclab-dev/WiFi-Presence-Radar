"""RFSentinel: Zero-dependency passive indoor motion & presence detection via RF multipath sensor fusion."""

__version__ = "1.0.0"
__author__ = "gloseclab-dev"
__license__ = "MIT"

from .collector import RFCollector, RFMetric
from .dsp import DSPProcessor, DSPResult, RFState
from .alerts import AlertDispatcher

__all__ = [
    "__version__",
    "__author__",
    "__license__",
    "RFCollector",
    "RFMetric",
    "DSPProcessor",
    "DSPResult",
    "RFState",
    "AlertDispatcher",
]
