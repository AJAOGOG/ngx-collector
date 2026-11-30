from .ngnmarket import NgnMarket
from .stockanalysis import StockAnalysis
from .dmo import Dmo
from .ngx_official import NgxOfficial
from .eodhd import Eodhd

REGISTRY = {cls.name: cls for cls in (NgnMarket, StockAnalysis, Dmo, NgxOfficial, Eodhd)}
